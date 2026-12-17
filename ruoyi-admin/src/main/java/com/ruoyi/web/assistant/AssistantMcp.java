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
import com.ruoyi.flowable.service.process.AssistantDraftTools;
import com.ruoyi.flowable.service.process.AssistantSubmissionService;

@Configuration
@ConditionalOnProperty(name="assistant.enabled", havingValue="true")
public class AssistantMcp {
    static final String PATH="/internal/assistant/mcp";
    private static final String CONTEXT=AssistantAccess.Access.class.getName();

    @Bean
    ServletRegistrationBean<HttpServletStatelessServerTransport> assistantTransport(ObjectMapper json,
            StartableProcesses processes, AssistantDraftTools drafts, com.ruoyi.flowable.service.process.AssistantReviewService reviews,
            AssistantSubmissionService submissions, AssistantAccess access) throws Exception {
        var contracts=ToolContract.load(json);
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
                        var contract=contracts.get(0);
                        var visible=contracts.stream().filter(c -> actor.tools().contains(c.tool().name()))
                                .map(ToolContract::advertised).toList();
                        var list=Map.of("tools",visible,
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
        var server=McpServer.sync(transport).serverInfo("approvaplat","1")
                .jsonSchemaValidator(ToolContract.outputValidator(json));
        for (var contract : contracts) server.toolCall(contract.tool(),(ctx,call) -> {
            String name=contract.tool().name();
            boolean writing=name.equals("create_draft") || name.equals("patch_draft") || name.equals("prepare_review") || name.equals("submit_reviewed");
            var checked=(AssistantAccess.Access)ctx.get(CONTEXT);
            var event=checked.delivery();
            var actor=access.verify(event.eventId(),event.sessionId(),false);
            if (!actor.tools().contains(name)) return result(StartableProcesses.error("PERMISSION_DENIED","当前无权执行该操作"));
            if (call.meta()==null || !Integer.valueOf(contract.version()).equals(call.meta().get(ToolContract.VERSION))
                    || !contract.digest().equals(call.meta().get(ToolContract.DIGEST))) {
                throw new IllegalArgumentException("Contract changed; not dispatched");
            }
            if (!contract.valid(call.arguments())) {
                String code=name.startsWith("list_") ? "INVALID_FILTER" : "INVALID_ARGUMENT";
                return result(StartableProcesses.error(code,"请检查工具参数"));
            }
            var security=SecurityContextHolder.createEmptyContext();
            var employee=actor.employee();
            security.setAuthentication(new UsernamePasswordAuthenticationToken(employee,null,employee.getAuthorities()));
            SecurityContextHolder.setContext(security);
            try {
                audit(actor,"dispatch/"+name);
                var perms=employee.getPermissions();
                boolean maySee=perms.contains("*:*:*") || perms.contains("workflow:process:query");
                if ("submit_reviewed".equals(name)) {
                    if (!AssistantAccess.CLICK.equals(event.eventKind())) return result(AssistantSubmissionService.error("AUTHORIZATION_INVALID"));
                    return result(submissions.submit(employee.getUserId(),event.sessionId(),event.eventId(),call.arguments(),maySee));
                }
                if ("get_submission_result".equals(name))
                    return result(submissions.result(employee.getUserId(),(String)call.arguments().get("operationId"),maySee));
                if (AssistantAccess.TOOL.equals(name)) return result(processes.query(call.arguments()));
                if ("prepare_review".equals(name)) return result(reviews.prepare(new AssistantDraftTools.Request(
                        event.sessionId(),event.eventId(),name,call.arguments())));
                if (writing) return result(drafts.write(new AssistantDraftTools.Request(
                        event.sessionId(),event.eventId(),name,call.arguments())));
                return result(drafts.read(name,call.arguments()));
            } catch (ServiceException failure) {
                if (writing) throw failure; // Unknown commit outcome must never look like a business rejection.
                if (!AssistantAccess.TOOL.equals(name)) {
                    var rejection=AssistantDraftTools.rejection(name,failure);
                    if (rejection!=null) return result(rejection);
                }
                String code=failure.getSubCode();
                if ("QUERY_TOO_BROAD".equals(code)) return result(StartableProcesses.error(code,"范围过大，请增加筛选条件"));
                if ("RESULT_INCOMPLETE".equals(code)) return result(StartableProcesses.error(code,"未能取得完整集合"));
                if (Integer.valueOf(403).equals(failure.getCode())) return result(StartableProcesses.error("PERMISSION_DENIED","当前无权查询"));
                return result(StartableProcesses.error("QUERY_UNAVAILABLE","当前无法核实查询结果"));
            } catch (RuntimeException failure) {
                if (writing) throw failure;
                LoggerFactory.getLogger(AssistantMcp.class).warn("assistant read {} failed: {}",name,failure.getClass().getSimpleName());
                return result(StartableProcesses.error("QUERY_UNAVAILABLE","当前无法核实查询结果"));
            } finally { SecurityContextHolder.clearContext(); }
        });
        server.build();
        return new ServletRegistrationBean<>(servlet,PATH);
    }
    private static CallToolResult result(Map<String,Object> payload) {
        return CallToolResult.builder().structuredContent(payload).isError(payload.containsKey("error")).build();
    }
    private static void audit(AssistantAccess.Access a,String method) {
        // Protocol input must never inject untrusted strings into audit logs.
        String operation=switch(method) {
            case "initialize","notifications/initialized","tools/list","tools/call","dispatch/list_startable_processes",
                    "dispatch/describe_start_form","dispatch/list_my_drafts","dispatch/read_my_draft",
                    "dispatch/create_draft","dispatch/patch_draft","dispatch/prepare_review","dispatch/submit_reviewed","dispatch/get_submission_result" -> method;
            default -> "other";
        };
        LoggerFactory.getLogger(AssistantMcp.class).info("assistant event={} session={} employee={} method={}",
                a.delivery().eventId(),a.delivery().sessionId(),a.employee().getUserId(),operation);
    }
}
