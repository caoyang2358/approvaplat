package com.ruoyi.web.assistant;

import java.util.List;
import java.util.Map;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.web.servlet.ServletRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import tools.jackson.databind.ObjectMapper;
import io.modelcontextprotocol.common.McpTransportContext;
import io.modelcontextprotocol.server.McpServer;
import io.modelcontextprotocol.server.McpStatelessServerHandler;
import io.modelcontextprotocol.server.transport.HttpServletStatelessServerTransport;
import io.modelcontextprotocol.spec.McpSchema.*;
import io.modelcontextprotocol.spec.McpStatelessServerTransport;
import reactor.core.publisher.Mono;
import com.ruoyi.common.exception.ServiceException;

@Configuration
@ConditionalOnProperty(name="assistant.enabled", havingValue="true")
public class AssistantMcp {
    static final String PATH="/internal/assistant/mcp";
    private static final String CONTEXT=AssistantAccess.Access.class.getName();

    @Bean
    ServletRegistrationBean<HttpServletStatelessServerTransport> assistantTransport(ObjectMapper json,
            StartableProcesses processes, AssistantAccess access) throws Exception {
        var contract=ToolContract.load(json);
        var servlet=HttpServletStatelessServerTransport.builder().messageEndpoint(PATH)
                .contextExtractor(req -> McpTransportContext.create(Map.of(CONTEXT,req.getAttribute(CONTEXT)))).build();
        // Keep native initialize, notifications, error encoding, call dispatch and output validation.
        // The SDK's global tools/list needs a per-request authorized catalog.
        var transport=new McpStatelessServerTransport() {
            public List<String> protocolVersions() { return List.of("2025-11-25"); }
            public Mono<Void> closeGracefully() { return servlet.closeGracefully(); }
            public void setMcpHandler(McpStatelessServerHandler sdk) {
                servlet.setMcpHandler(new McpStatelessServerHandler() {
                    public Mono<JSONRPCResponse> handleRequest(McpTransportContext ctx, JSONRPCRequest request) {
                        var actor=(AssistantAccess.Access)ctx.get(CONTEXT);
                        audit(actor,request.method());
                        if (!"tools/list".equals(request.method())) return sdk.handleRequest(ctx,request);
                        if (request.params() instanceof Map<?,?> params && params.get("cursor")!=null) {
                            return Mono.just(new JSONRPCResponse("2.0",request.id(),null,
                                    new JSONRPCResponse.JSONRPCError(-32602,"Invalid catalog cursor",null)));
                        }
                        var list=Map.of("tools",actor.canList() ? List.of(contract.advertised()) : List.of(),
                                "_meta",Map.of(ToolContract.VERSION,contract.version(),
                                        ToolContract.REVISION,contract.revision()));
                        return Mono.just(new JSONRPCResponse("2.0",request.id(),list,null));
                    }
                    public Mono<Void> handleNotification(McpTransportContext ctx,JSONRPCNotification note) {
                        audit((AssistantAccess.Access)ctx.get(CONTEXT),note.method());
                        return sdk.handleNotification(ctx,note);
                    }
                });
            }
        };
        McpServer.sync(transport).serverInfo("approvaplat","1").toolCall(contract.tool(),(ctx,call) -> {
            var checked=(AssistantAccess.Access)ctx.get(CONTEXT);
            var event=checked.delivery();
            var actor=access.verify(event.eventId(),event.sessionId(),false);
            if (!actor.canList()) return result(StartableProcesses.error("PERMISSION_DENIED","当前无权查询可发起流程"));
            if (call.meta()==null || !Integer.valueOf(contract.version()).equals(call.meta().get(ToolContract.VERSION))
                    || !contract.digest().equals(call.meta().get(ToolContract.DIGEST))) {
                throw new IllegalArgumentException("Contract changed; not dispatched");
            }
            var security=SecurityContextHolder.createEmptyContext();
            var employee=actor.employee();
            security.setAuthentication(new UsernamePasswordAuthenticationToken(employee,null,employee.getAuthorities()));
            SecurityContextHolder.setContext(security);
            try {
                audit(actor,"dispatch/list_startable_processes");
                return result(processes.query(call.arguments()));
            } catch (ServiceException failure) {
                String code=failure.getSubCode();
                if ("QUERY_TOO_BROAD".equals(code)) return result(StartableProcesses.error(code,"范围过大，请增加筛选条件"));
                if ("RESULT_INCOMPLETE".equals(code)) return result(StartableProcesses.error(code,"未能取得完整部署集合"));
                if (Integer.valueOf(403).equals(failure.getCode())) return result(StartableProcesses.error("PERMISSION_DENIED","当前无权查询"));
                return result(StartableProcesses.error("QUERY_UNAVAILABLE","当前无法核实流程目录"));
            } catch (RuntimeException failure) {
                return result(StartableProcesses.error("QUERY_UNAVAILABLE","当前无法核实流程目录"));
            } finally { SecurityContextHolder.clearContext(); }
        }).build();
        return new ServletRegistrationBean<>(servlet,PATH);
    }
    private static CallToolResult result(Map<String,Object> payload) {
        return CallToolResult.builder().structuredContent(payload).isError(payload.containsKey("error")).build();
    }
    private static void audit(AssistantAccess.Access a,String method) {
        // Protocol input must never inject untrusted strings into audit logs.
        String operation=switch(method) {
            case "initialize","notifications/initialized","tools/list","tools/call","dispatch/list_startable_processes" -> method;
            default -> "other";
        };
        LoggerFactory.getLogger(AssistantMcp.class).info("assistant event={} session={} employee={} method={}",
                a.delivery().eventId(),a.delivery().sessionId(),a.employee().getUserId(),operation);
    }
}
