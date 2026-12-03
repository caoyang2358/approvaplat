package com.ruoyi.web.assistant;

import java.util.Collections;
import java.util.regex.Pattern;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;
import org.springframework.web.server.ResponseStatusException;
import jakarta.servlet.http.HttpServletResponse;

@Configuration
@ConditionalOnProperty(name="assistant.enabled", havingValue="true")
public class AssistantPrivateSecurity {
    private static final Pattern ID=Pattern.compile("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}");
    private static String one(HttpServletRequest req,String name) {
        var values=Collections.list(req.getHeaders(name));
        return values.size()==1 ? values.get(0) : "";
    }
    @Bean @Order(1)
    SecurityFilterChain assistantPrivate(HttpSecurity http, AssistantAccess access) throws Exception {
        return http.securityMatcher("/internal/assistant/**").csrf(c -> c.disable())
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(r -> r.anyRequest().permitAll())
                .addFilterBefore((request,response,chain) -> {
                    var req=(HttpServletRequest)request;
                    var res=(HttpServletResponse)response;
                    if (!req.isSecure() || req.getHeader("Origin")!=null || req.getHeader("Authorization")!=null
                            || !access.authenticates(one(req,"X-Approva-Service-Key"))) { res.setStatus(401); return; }
                    String event=one(req,"X-Approva-Event-Ref"), session=one(req,"X-Approva-Session");
                    if (!ID.matcher(event).matches() || !ID.matcher(session).matches()) { res.setStatus(403); return; }
                    try {
                        var ctx=switch (req.getRequestURI()) {
                            case "/internal/assistant/finish" -> access.verifyFinish(event,session);
                            case "/internal/assistant/result", "/internal/assistant/receipt" -> access.resultReference(event,session);
                            default -> access.verify(event,session,false);
                        };
                        req.setAttribute(AssistantAccess.Access.class.getName(),ctx);
                    } catch (ResponseStatusException denied) { res.setStatus(denied.getStatusCode().value()); return; }
                    catch (RuntimeException unavailable) { res.setStatus(503); return; }
                    chain.doFilter(request,response);
                },UsernamePasswordAuthenticationFilter.class).build();
    }
}
