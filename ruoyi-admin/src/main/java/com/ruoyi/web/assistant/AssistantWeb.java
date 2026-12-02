package com.ruoyi.web.assistant;

import java.net.URI;
import java.net.Proxy;
import java.net.ProxySelector;
import java.net.SocketAddress;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;
import jakarta.servlet.http.HttpServletRequest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import com.ruoyi.common.utils.SecurityUtils;

@RestController
@ConditionalOnProperty(name="assistant.enabled", havingValue="true")
public class AssistantWeb {
    private static final Logger log = LoggerFactory.getLogger(AssistantWeb.class);
    private final AssistantAccess access;
    private final ObjectMapper json;
    private final URI receiver;
    private final String key;
    private final HttpClient http;
    AssistantWeb(AssistantAccess access,ObjectMapper json,@Value("${assistant.receiver}") URI receiver,
            @Value("${assistant.delivery-key}") String key,
            @Value("${assistant.receiver-ca-file}") String receiverCaFile) {
        if (!"https".equals(receiver.getScheme()) || receiver.getHost()==null
                || !List.of("127.0.0.1","localhost","::1").contains(receiver.getHost())
                || receiver.getUserInfo()!=null
                || !"/internal/assistant/events".equals(receiver.getPath()) || receiver.getQuery()!=null || receiver.getFragment()!=null) {
            throw new IllegalArgumentException("Private HTTPS event receiver required");
        }
        this.access=access; this.json=json; this.receiver=receiver; this.key=key;
        this.http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5))
                .followRedirects(HttpClient.Redirect.NEVER)
                .proxy(new ProxySelector() {
                    public List<Proxy> select(URI uri) { return List.of(Proxy.NO_PROXY); }
                    public void connectFailed(URI uri, SocketAddress address, java.io.IOException failure) { }
                })
                .sslContext(trustOnly(receiverCaFile)).build();
    }

    private static SSLContext trustOnly(String certificatePath) {
        try (var input = Files.newInputStream(Path.of(certificatePath))) {
            var certificate = (X509Certificate) CertificateFactory.getInstance("X.509").generateCertificate(input);
            var trust = KeyStore.getInstance(KeyStore.getDefaultType());
            trust.load(null, null);
            trust.setCertificateEntry("assistant-receiver", certificate);
            var managers = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
            managers.init(trust);
            var context = SSLContext.getInstance("TLS");
            context.init(null, managers.getTrustManagers(), null);
            return context;
        } catch (Exception failure) {
            throw new IllegalStateException("Cannot load the pinned assistant receiver certificate", failure);
        }
    }

    @PostMapping("/assistant/sessions")
    public Map<String,String> session() { return Map.of("sessionId",access.createSession(SecurityUtils.getUserId())); }

    /** Keep assistant boundary failures as HTTP statuses instead of the platform's AjaxResult envelope. */
    @ExceptionHandler(ResponseStatusException.class)
    ResponseEntity<Void> assistantStatus(ResponseStatusException failure) {
        return ResponseEntity.status(failure.getStatusCode()).build();
    }

    public record EmployeeQuery(UUID inputId) {}
    @PostMapping("/assistant/sessions/{sessionId}/startable-processes")
    public JsonNode requestList(@PathVariable UUID sessionId,@RequestBody EmployeeQuery input) {
        if (input.inputId()==null) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        var event=access.assign(SecurityUtils.getLoginUser(),sessionId.toString(),input.inputId().toString());
        try {
            access.verify(event.eventId(),event.sessionId(),false);
            var req=HttpRequest.newBuilder(receiver).timeout(Duration.ofSeconds(30))
                    .header("Content-Type","application/json").header("X-Approva-Service-Key",key)
                    .POST(HttpRequest.BodyPublishers.ofByteArray(json.writeValueAsBytes(event))).build();
            var reply=http.send(req,HttpResponse.BodyHandlers.ofByteArray());
            log.info("assistant event receiver response event={} status={}", event.eventId(), reply.statusCode());
            if (reply.statusCode()!=200) {
                log.warn("assistant event receiver rejected event={} status={}", event.eventId(), reply.statusCode());
                throw new ResponseStatusException(HttpStatus.BAD_GATEWAY);
            }
            var live=access.verify(event.eventId(),event.sessionId(),true);
            if (!live.canList()) throw AssistantAccess.denied();
            return json.readTree(reply.body());
        } catch (java.io.IOException e) {
            log.warn("assistant event receiver connection failed event={} cause={}", event.eventId(), e.getClass().getSimpleName());
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }
        catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            log.warn("assistant event receiver wait interrupted event={}", event.eventId());
            throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE);
        }
        finally { access.finish(event); }
    }

    public record Reference(String eventId,String sessionId) {}
    private AssistantAccess.Access bound(HttpServletRequest request,Reference ref) {
        var ctx=(AssistantAccess.Access)request.getAttribute(AssistantAccess.Access.class.getName());
        if (ctx==null || !ctx.delivery().eventId().equals(ref.eventId()) || !ctx.delivery().sessionId().equals(ref.sessionId())) throw AssistantAccess.denied();
        return ctx;
    }
    @PostMapping("/internal/assistant/context")
    public Map<String,Object> context(HttpServletRequest req,@RequestBody Reference ref) { return bound(req,ref).view(); }

    @PostMapping("/internal/assistant/finish")
    public Map<String,Boolean> finish(HttpServletRequest req,@RequestBody Reference ref) {
        access.finish(bound(req,ref).delivery());
        return Map.of("closed",true);
    }
}
