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
import com.ruoyi.flowable.service.process.AssistantDraftTools;
import com.ruoyi.flowable.service.process.AssistantReviewService;
import com.ruoyi.flowable.service.process.AssistantSubmissionService;
import com.ruoyi.common.exception.ServiceException;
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
    private final AssistantDraftTools drafts;
    private final AssistantReviewService reviews;
    private final AssistantSubmissionService submissions;
    private final ObjectMapper json;
    private final URI receiver;
    private final String key;
    private final HttpClient http;
    AssistantWeb(AssistantAccess access,AssistantDraftTools drafts,AssistantReviewService reviews,
            AssistantSubmissionService submissions,ObjectMapper json,@Value("${assistant.receiver}") URI receiver,
            @Value("${assistant.delivery-key}") String key,
            @Value("${assistant.receiver-ca-file}") String receiverCaFile) {
        this.reviews=reviews;
        this.submissions=submissions;
        this.drafts=drafts;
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

    @GetMapping("/assistant/sessions")
    public List<String> sessions() { return access.sessions(SecurityUtils.getUserId()); }

    @GetMapping("/assistant/conversations")
    public Map<String,Object> conversations() {
        return access.conversationOverview(SecurityUtils.getUserId());
    }

    public record SessionTitle(String title) {}

    @PutMapping("/assistant/sessions/{sessionId}")
    public SessionTitle rename(@PathVariable UUID sessionId, @RequestBody SessionTitle input) {
        String title = input.title() == null ? "" : input.title().strip();
        if (title.isEmpty() || title.length() > 80 || title.contains("\n") || title.contains("\r"))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        access.renameSession(SecurityUtils.getUserId(), sessionId.toString(), title);
        return new SessionTitle(title);
    }

    @DeleteMapping("/assistant/sessions/{sessionId}")
    public ResponseEntity<?> delete(@PathVariable UUID sessionId) {
        if (!access.deleteSession(SecurityUtils.getUserId(), sessionId.toString()))
            return ResponseEntity.status(HttpStatus.CONFLICT)
                    .body(Map.of("code", 409, "msg", "会话中还有消息正在处理，请稍后再删除。"));
        return ResponseEntity.ok(Map.of("deleted", true));
    }

    @GetMapping("/assistant/sessions/{sessionId}/messages")
    public List<Map<String,Object>> history(@PathVariable UUID sessionId) {
        long owner=SecurityUtils.getUserId();
        var messages=access.history(owner,sessionId.toString());
        var scope=access.current(owner);
        if (scope.contains("read_my_draft"))
            reviews.attachCards(owner,sessionId.toString(),messages,scope.contains("prepare_review"));
        return messages;
    }

    @PostMapping("/assistant/sessions/{session}/reviews/{review}/present")
    @org.springframework.transaction.annotation.Transactional
    public Map<String,Object> present(@PathVariable UUID session,@PathVariable UUID review,@RequestBody EmployeeQuery input) {
        long owner=SecurityUtils.getUserId();
        access.lockSession(owner,session.toString());
        if (!access.current(owner).contains("read_my_draft") || input.inputId()==null) throw AssistantAccess.denied();
        return reviews.present(owner,session.toString(),review.toString(),input.inputId().toString());
    }

    public record ClickInput(UUID presentationEventId,UUID inputId) {}

    @PostMapping("/assistant/sessions/{session}/reviews/{review}/click")
    public JsonNode click(@PathVariable UUID session,@PathVariable UUID review,@RequestBody ClickInput input) {
        if (input.inputId()==null || input.presentationEventId()==null) throw AssistantAccess.denied();
        var login=SecurityUtils.getLoginUser();
        var click=new AssistantSubmissionService.Click(session.toString(),review.toString(),
                input.presentationEventId().toString(),input.inputId().toString());
        var registered=access.click(login,click,submissions);
        var d=new AssistantAccess.Delivery(registered.event(),click.session(),AssistantAccess.CLICK);
        JsonNode feedback=json.valueToTree(Map.of("outcome","pending"));
        if (!registered.first()) return feedback;
        try {
            var request=HttpRequest.newBuilder(receiver).timeout(Duration.ofSeconds(40))
                    .header("Content-Type","application/json").header("X-Approva-Service-Key",key)
                    .POST(HttpRequest.BodyPublishers.ofByteArray(json.writeValueAsBytes(d))).build();
            var reply=http.send(request,HttpResponse.BodyHandlers.ofByteArray());
            if (reply.statusCode()==200 && access.verify(d.eventId(),d.sessionId(),false).tools().contains("get_submission_result"))
                feedback=json.readTree(reply.body());
        } catch (java.io.IOException failure) {
            log.warn("click delivery uncertain event={}",d.eventId());
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } finally {
            access.feedback(d,json.writeValueAsString(feedback));
        }
        return feedback;
    }

    @PostMapping("/internal/assistant/claim")
    public Map<String,Object> claim(HttpServletRequest req,@RequestBody Reference ref) {
        var actor=bound(req,ref);
        if (!AssistantAccess.CLICK.equals(actor.delivery().eventKind())) throw AssistantAccess.denied();
        return submissions.claim(actor.employee().getUserId(),ref.sessionId(),ref.eventId());
    }

    @ExceptionHandler(ServiceException.class)
    ResponseEntity<Map<String,String>> reviewFailure(ServiceException failure) {
        return ResponseEntity.status(409).body(Map.of("message","该申请已变化、已提交或不可用，请核对原申请。"));
    }

    public record TextInput(UUID inputId,String content) {
        @com.fasterxml.jackson.annotation.JsonAnySetter
        public void unknown(String field,Object ignored) {
            throw new IllegalArgumentException("Text input accepts only inputId and content");
        }
    }
    @PostMapping({"/assistant/sessions/messages", "/assistant/sessions/{sessionId}/messages"})
    public AssistantAccess.Delivery text(@PathVariable(required=false) UUID sessionId,@RequestBody TextInput input) {
        if (input.inputId()==null || input.content()==null || input.content().isBlank() || input.content().length()>16_384)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        return access.assign(SecurityUtils.getLoginUser(), sessionId == null ? null : sessionId.toString(),
                input.inputId().toString(), input.content());
    }

    private final java.util.Set<String> delivering = java.util.concurrent.ConcurrentHashMap.newKeySet();

    private final java.util.concurrent.ScheduledExecutorService redelivery =
            java.util.concurrent.Executors.newSingleThreadScheduledExecutor(task -> {
                var thread = new Thread(task,"assistant-event-redelivery");
                thread.setDaemon(true);
                return thread;
            });

    @org.springframework.context.event.EventListener(org.springframework.boot.context.event.ApplicationReadyEvent.class)
    void startRedelivery() {
        redelivery.scheduleWithFixedDelay(() -> {
            try { dispatchPending(); }
            catch (RuntimeException failure) { log.warn("assistant event dispatch unavailable: {}",failure.getClass().getSimpleName()); }
        },0,2,java.util.concurrent.TimeUnit.SECONDS);
    }

    @jakarta.annotation.PreDestroy
    void stopRedelivery() { redelivery.shutdownNow(); }

    void dispatchPending() {
        for (var event: access.pendingText()) {
            if (!delivering.add(event.eventId())) continue;
            try {
                if (!access.startDelivery(event)) {
                    delivering.remove(event.eventId());
                    continue;
                }
                var req=HttpRequest.newBuilder(receiver).timeout(Duration.ofSeconds(5))
                        .header("Content-Type","application/json").header("X-Approva-Service-Key",key)
                        .POST(HttpRequest.BodyPublishers.ofByteArray(json.writeValueAsBytes(event))).build();
                http.sendAsync(req,HttpResponse.BodyHandlers.discarding())
                        .whenComplete((reply,error)->delivering.remove(event.eventId()));
            } catch (RuntimeException failure) {
                delivering.remove(event.eventId());
                throw failure;
            }
        }
    }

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
            if (!live.tools().contains(AssistantAccess.TOOL)) throw AssistantAccess.denied();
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
    public Map<String,Object> context(HttpServletRequest req,@RequestBody Reference ref) { return access.context(bound(req,ref)); }

    public record Result(String eventId,String sessionId,String resultRef,String content) {}
    public record Admission(String eventId,String sessionId,String previousEvent) {}
    @PostMapping("/internal/assistant/admit")
    public Map<String,Boolean> admit(HttpServletRequest req,@RequestBody Admission input) {
        var ctx=bound(req,new Reference(input.eventId(),input.sessionId()));
        if (!ctx.historyAllowed()) throw AssistantAccess.denied();
        return Map.of("first",access.admit(ctx.delivery(),input.previousEvent()));
    }
    @PostMapping("/internal/assistant/receipt")
    public Map<String,Boolean> receipt(HttpServletRequest req,@RequestBody Reference ref) {
        return Map.of("received",access.received(bound(req,ref).delivery()));
    }

    public record Locate(String eventId,String sessionId,UUID draftId,UUID reviewId,boolean openOnly) {}
    @PostMapping("/internal/assistant/operation-binding")
    public Map<String,Object> locate(HttpServletRequest req,@RequestBody Locate input) {
        var ctx=bound(req,new Reference(input.eventId(),input.sessionId()));
        if (!ctx.purposes().contains("check_submission") || input.draftId()==null) throw AssistantAccess.denied();
        return submissions.locate(ctx.employee().getUserId(),input.draftId().toString(),
                input.reviewId()==null?null:input.reviewId().toString(),input.openOnly());
    }

    @PostMapping("/internal/assistant/events/{event}/review-actions")
    public Map<String,Object> close(HttpServletRequest req,@PathVariable String event,@RequestBody WriteLookup input) {
        var ctx=bound(req,new Reference(input.eventId(),input.sessionId()));
        var args=input.request();
        if (!event.equals(input.eventId()) || !event.equals(input.inputEventId()) || !"handle_review_request".equals(input.tool())
                || !ctx.purposes().contains(args.get("purpose")) || "check_submission".equals(args.get("purpose"))
                || !args.keySet().equals(java.util.Set.of("purpose","draftId","reviewId","operationId","requestKey","callId"))
                || args.values().stream().anyMatch(v -> !(v instanceof String s) || s.isBlank())) throw AssistantAccess.denied();
        var employee=ctx.employee();
        var auth=new org.springframework.security.authentication.UsernamePasswordAuthenticationToken(
                employee,null,employee.getAuthorities());
        var security=org.springframework.security.core.context.SecurityContextHolder.getContext();
        security.setAuthentication(auth);
        try {
            var perms=employee.getPermissions();
            return submissions.close(new AssistantDraftTools.Request(input.sessionId(),event,input.tool(),args),
                    perms.contains("*:*:*") || perms.contains("workflow:process:query"));
        } finally { security.setAuthentication(null); }
    }

    public record WriteLookup(String eventId,String sessionId,String inputEventId,String tool,Map<String,Object> request) {}

    @PostMapping("/internal/assistant/write-receipt")
    public Map<String,Object> writeReceipt(HttpServletRequest req,@RequestBody WriteLookup input) {
        var actor=bound(req,new Reference(input.eventId(),input.sessionId()));
        boolean allowed="handle_review_request".equals(input.tool()) ? actor.purposes().contains(input.request().get("purpose"))
                : java.util.Set.of("create_draft","patch_draft","prepare_review").contains(input.tool()) && actor.tools().contains(input.tool());
        if (!allowed || !(input.request().get("requestKey") instanceof String))
            throw AssistantAccess.denied();
        return drafts.receipt(actor.employee().getUserId(),new AssistantDraftTools.Request(
                input.sessionId(),input.inputEventId(),input.tool(),input.request()));
    }

    @PostMapping("/internal/assistant/result")
    public Map<String,String> result(HttpServletRequest req,@RequestBody Result result) {
        var ctx=bound(req,new Reference(result.eventId(),result.sessionId()));
        access.acceptResult(ctx.delivery(),result.resultRef(),result.content());
        return Map.of("resultRef",result.resultRef());
    }

    @PostMapping("/internal/assistant/finish")
    public Map<String,Boolean> finish(HttpServletRequest req,@RequestBody Reference ref) {
        access.finish(bound(req,ref).delivery());
        return Map.of("closed",true);
    }
}
