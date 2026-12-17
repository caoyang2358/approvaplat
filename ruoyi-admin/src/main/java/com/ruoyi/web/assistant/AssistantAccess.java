package com.ruoyi.web.assistant;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import com.ruoyi.common.core.domain.model.LoginUser;
import com.ruoyi.common.utils.uuid.IdUtils;
import com.ruoyi.framework.web.service.SysPermissionService;
import com.ruoyi.framework.web.service.TokenService;

@Service
@ConditionalOnProperty(name="assistant.enabled", havingValue="true")
public class AssistantAccess {
    private static final Logger log = LoggerFactory.getLogger(AssistantAccess.class);
    static final String TOOL = "list_startable_processes";
    static final String CLICK = "review_confirm";
    static final String TEXT = "employee_text";
    static final String CLIENT = "approvaplat-assistant";
    record Delivery(String eventId, String sessionId, String eventKind) {}
    record Access(LoginUser employee, Delivery delivery, List<String> tools, String authRef, String fingerprint,
                  boolean historyAllowed) {
        List<String> purposes() {
            if (!TEXT.equals(delivery.eventKind()) || !tools.contains("get_submission_result")) return List.of();
            var result=new java.util.ArrayList<>(List.of("check_submission"));
            if (tools.contains("patch_draft")) result.add("resume_fields");
            if (tools.contains("prepare_review")) result.add("resume_review");
            return result;
        }
        Map<String,Object> view() {
            return Map.of("authContextRef", authRef, "scopeFingerprint", fingerprint, "historyAllowed", historyAllowed,
                    "allowedMcp", tools, "allowedPurposes", purposes(), "controlEndpoints", purposes().isEmpty() ? List.of() : List.of("review-actions"));
        }
    }
    private final JdbcTemplate db;
    private final TokenService tokens;
    private final SysPermissionService permissions;
    private final String incoming;
    private final boolean historyPolicy;
    private final boolean syntheticOnlyPolicy;
    private final List<Long> syntheticEmployees;

    boolean modelDataAllowed(long owner) {
        return historyPolicy && (!syntheticOnlyPolicy || syntheticEmployees.contains(owner));
    }

    private String modelPolicyReason(boolean allowed) {
        if (!historyPolicy) return "当前运行环境的数据使用政策未允许将会话内容发送给模型。";
        if (syntheticOnlyPolicy) {
            if (allowed) return "本机演示仅可输入合成素材，请勿输入真实员工业务数据或票据信息。";
            return "当前开发环境仅允许合成演示素材发送给模型，此账号的会话内容无法发送。";
        }
        return "";
    }

    AssistantAccess(JdbcTemplate db, TokenService tokens, SysPermissionService permissions,
            @Value("${assistant.client-key}") String incoming, @Value("${assistant.delivery-key}") String outgoing,
            @Value("${assistant.history-allowed:false}") boolean historyPolicy,
            @Value("#{environment.matchesProfiles('assistant-fixture')}") boolean syntheticOnlyPolicy,
            @Value("${assistant.fixture-employees:}") List<Long> syntheticEmployees) {
        if (incoming.length() < 32 || outgoing.length() < 32 || incoming.equals(outgoing)) {
            throw new IllegalArgumentException("Configure distinct assistant service keys of at least 32 characters");
        }
        this.db = db;
        this.tokens = tokens;
        this.permissions = permissions;
        this.incoming = incoming;
        this.historyPolicy = historyPolicy;
        this.syntheticOnlyPolicy = syntheticOnlyPolicy;
        this.syntheticEmployees = List.copyOf(syntheticEmployees);
    }
    boolean authenticates(String presented) {
        return MessageDigest.isEqual(bytes(incoming), bytes(presented));
    }
    private static byte[] bytes(String text) { return text.getBytes(StandardCharsets.UTF_8); }
    private String ref(String text) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(tokens.deriveAes256Key("assistant-auth-scope").getEncoded(), "HmacSHA256"));
            return HexFormat.of().formatHex(mac.doFinal(bytes(text)));
        } catch (java.security.GeneralSecurityException e) { throw new IllegalStateException(e); }
    }
    static boolean mayList(LoginUser employee) {
        return employee.getPermissions().contains("*:*:*") || employee.getPermissions().contains("workflow:process:startList");
    }
    static List<String> scope(LoginUser employee, String kind) {
        var tools = new java.util.ArrayList<String>();
        if (TEXT.equals(kind) || CLICK.equals(kind)) {
            var p=employee.getPermissions();
            if (p.contains("*:*:*") || p.containsAll(List.of("workflow:process:draftQuery","workflow:attachment:query"))) tools.add("get_submission_result");
            if (CLICK.equals(kind)) {
                if (scope(employee,TEXT).contains("prepare_review")) tools.add("submit_reviewed");
                return tools;
            }
        }
        if (mayList(employee)) tools.add(TOOL);
        if (TEXT.equals(kind)) {
            var permissions = employee.getPermissions();
            boolean all = permissions.contains("*:*:*");
            if (all || permissions.contains("workflow:process:start")) tools.add("describe_start_form");
            if (all || permissions.contains("workflow:process:draftList")) tools.add("list_my_drafts");
            if (all || permissions.contains("workflow:process:draftQuery")
                    && permissions.contains("workflow:attachment:query")) tools.add("read_my_draft");
            if (all || permissions.containsAll(List.of("workflow:process:draftQuery","workflow:attachment:query",
                    "workflow:process:draftSubmit"))) tools.add("prepare_review");
            if (all || permissions.contains("workflow:process:draftSave")) {
                tools.add("create_draft");
                tools.add("patch_draft");
            }
        }
        return tools;
    }
    static ResponseStatusException denied() { return new ResponseStatusException(HttpStatus.FORBIDDEN); }

    public String createSession(long owner) {
        return createSession(owner, null);
    }

    private String createSession(long owner, String firstInput) {
        for (int attempt=0; attempt<4; attempt++) {
            String id = IdUtils.randomUUID();
            try {
                db.update("INSERT INTO wf_assistant_session(session_id,owner_id,first_input_id) VALUES(?,?,?)",
                        id, owner, firstInput);
                return id;
            } catch (DuplicateKeyException collision) {
                // A lost first response leaves the caller with only its original input ID.
                if (firstInput != null) {
                    var existing = db.queryForList("""
                            SELECT session_id FROM wf_assistant_session
                            WHERE owner_id=? AND first_input_id=? FOR UPDATE
                            """, String.class, owner, firstInput);
                    if (!existing.isEmpty()) return existing.get(0);
                }
                if (attempt == 3) throw collision;
            }
        }
        throw new IllegalStateException();
    }

    @Transactional
    public Delivery assign(LoginUser login, String session, String input) {
        return assign(login,session,input,null);
    }

    @Transactional
    public Delivery assign(LoginUser login, String session, String input, String text) {
        String kind = text == null ? TOOL : TEXT;
        if (session == null) session = createSession(login.getUserId(), input);
        lockSession(login.getUserId(), session);
        var previous = db.queryForList("SELECT event_id,login_ref,event_kind,input_text FROM wf_assistant_event WHERE session_id=? AND input_id=?", session, input);
        if (!previous.isEmpty()) {
            var row = previous.get(0);
            if (!login.getToken().equals(row.get("login_ref"))) throw denied();
            if (!kind.equals(row.get("event_kind")) || !java.util.Objects.equals(text,row.get("input_text")))
                throw new ResponseStatusException(HttpStatus.CONFLICT);
            return new Delivery((String)row.get("event_id"), session, kind);
        }
        LoginUser current = permissions.loadIdentity(login.getUserId());
        if (current == null) throw denied();
        String event = IdUtils.randomUUID();
        Long seq = text == null ? null : db.queryForObject(
                "SELECT COALESCE(MAX(session_seq),0)+1 FROM wf_assistant_event WHERE session_id=?", Long.class,session);
        db.update("""
                INSERT INTO wf_assistant_event(event_id,session_id,input_id,login_ref,event_kind,recipient,allow_list,tool_scope,
                    expires_at,session_seq,input_text) VALUES(?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP(6) + INTERVAL 180 SECOND,?,?)
                """, event, session, input, login.getToken(), kind, CLIENT, mayList(current),String.join(",",scope(current,kind)),seq,text);
        return new Delivery(event, session, kind);
    }

    List<String> current(long owner) {
        var employee=permissions.loadIdentity(owner);
        if (employee==null) throw denied();
        return scope(employee,TEXT);
    }

    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.REPEATABLE_READ)
    public com.ruoyi.flowable.service.process.AssistantSubmissionService.Registered click(LoginUser login,
            com.ruoyi.flowable.service.process.AssistantSubmissionService.Click click,
            com.ruoyi.flowable.service.process.AssistantSubmissionService submissions) {
        lockSession(login.getUserId(),click.session());
        var employee=permissions.loadIdentity(login.getUserId());
        if (employee==null) throw denied();
        var allowed=scope(employee,CLICK);
        if (!allowed.contains("get_submission_result")) throw denied();
        return submissions.register(login.getUserId(),login.getToken(),click,CLIENT,allowed);
    }

    void feedback(Delivery d,String feedback) {
        db.update("""
                UPDATE wf_assistant_event SET closed_at=CURRENT_TIMESTAMP(6),click_feedback=?
                WHERE event_id=? AND event_kind=? AND closed_at IS NULL
                """,feedback,d.eventId(),CLICK);
    }

    public Access verify(String event, String session, boolean allowClosed) {
        var records = db.query("""
                SELECT e.login_ref,s.owner_id,COALESCE(e.tool_scope,IF(e.allow_list,'list_startable_processes','')),e.closed_at,e.event_kind FROM wf_assistant_event e
                JOIN wf_assistant_session s ON s.session_id=e.session_id
                WHERE e.event_id=? AND s.session_id=? AND s.revoked_at IS NULL AND e.recipient=? AND e.event_kind IN (?,?,?)
                  AND CURRENT_TIMESTAMP(6)<e.expires_at AND (e.event_kind=? OR e.first_dispatch IS NOT NULL)
                """, (rs,n) -> new Binding(rs.getString(1),rs.getLong(2),rs.getString(3),rs.getTimestamp(4)!=null,rs.getString(5)),
                event,session,CLIENT,TOOL,TEXT,CLICK,TOOL);
        if (records.size()!=1) {
            log.warn("assistant event lookup denied event={} session={} matches={}", event, session, records.size());
            throw denied();
        }
        var row=records.get(0);
        if (row.closed && !allowClosed) {
            log.warn("assistant event already closed event={} session={}", event, session);
            throw denied();
        }
        LoginUser original = tokens.readOriginalLogin(row.login);
        boolean tokenMatches = original != null && row.login.equals(original.getToken());
        boolean ownerMatches = original != null && original.getUserId() != null && original.getUserId() == row.owner;
        if (original==null || !tokenMatches || !ownerMatches) {
            log.warn("assistant employee login denied event={} session={} owner={} present={} tokenMatches={} ownerMatches={}",
                    event, session, row.owner, original != null, tokenMatches, ownerMatches);
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
        }
        LoginUser current=permissions.loadIdentity(row.owner);
        if (current==null) {
            log.warn("assistant current employee identity unavailable event={} owner={}", event, row.owner);
            throw denied();
        }
        var allowed=scope(current,row.kind);
        allowed.retainAll(List.of(row.cap.split(",")));
        return new Access(current,new Delivery(event,session,row.kind),allowed,
                ref(String.join("|",Long.toString(row.owner),row.login,session,CLIENT,"approval-mcp")),
                ref(String.join(",",allowed)),modelDataAllowed(row.owner));
    }

    Access verifyFinish(String event, String session) {
        Integer matches = db.queryForObject("""
                SELECT COUNT(*) FROM wf_assistant_event e
                JOIN wf_assistant_session s ON s.session_id=e.session_id
                WHERE e.event_id=? AND s.session_id=? AND e.recipient=? AND e.event_kind=?
                """, Integer.class,event,session,CLIENT,TOOL);
        if (matches == null || matches != 1) throw denied();
        return new Access(null,new Delivery(event,session,TOOL),List.of(),"","",false);
    }
    Access resultReference(String event, String session) {
        var ids=db.queryForList("SELECT event_id FROM wf_assistant_event WHERE event_id=? AND session_id=? AND event_kind=? AND recipient=?",
                String.class,event,session,TEXT,CLIENT);
        if (ids.size()!=1) throw denied();
        return new Access(null,new Delivery(event,session,TEXT),List.of(),"","",false);
    }

    Map<String,Object> context(Access access) {
        if (!TEXT.equals(access.delivery.eventKind) || !access.historyAllowed) return access.view();
        var row=db.queryForMap("""
                SELECT input_text AS content,UNIX_TIMESTAMP(first_dispatch) AS delivered,UNIX_TIMESTAMP(expires_at) AS expires
                FROM wf_assistant_event WHERE event_id=? AND closed_at IS NULL
                """,access.delivery.eventId);
        row.putAll(access.view());
        return row;
    }

    List<String> sessions(long owner) {
        return db.queryForList("SELECT session_id FROM wf_assistant_session WHERE owner_id=? AND revoked_at IS NULL ORDER BY created_at DESC,session_id",
                String.class,owner);
    }

    void lockSession(long owner, String session) {
        var owners = db.queryForList("SELECT owner_id FROM wf_assistant_session WHERE session_id=? AND revoked_at IS NULL FOR UPDATE",
                Long.class, session);
        if (!owners.equals(List.of(owner))) throw denied();
    }

    @Transactional
    public void renameSession(long owner, String session, String title) {
        lockSession(owner, session);
        db.update("UPDATE wf_assistant_session SET title=? WHERE session_id=?", title, session);
    }

    @Transactional
    public boolean deleteSession(long owner, String session) {
        // Admission and revocation lock the same row. Never strand queued or running work.
        lockSession(owner, session);
        if (!db.queryForList("""
                SELECT event_id FROM wf_assistant_event WHERE session_id=? AND closed_at IS NULL AND event_kind<>'review_confirm' LIMIT 1
                """, String.class, session).isEmpty()) return false;
        db.update("UPDATE wf_assistant_session SET revoked_at=CURRENT_TIMESTAMP(6) WHERE session_id=?", session);
        return true;
    }

    Map<String,Object> conversationOverview(long owner) {
        if (permissions.loadIdentity(owner) == null) throw denied();
        boolean modelAllowed = modelDataAllowed(owner);
        var conversations = db.queryForList("""
                SELECT s.session_id AS sessionId, s.created_at AS createdAt,
                       COALESCE(s.title, LEFT(first_msg.input_text, 48)) AS title,
                       (SELECT CAST(UNIX_TIMESTAMP(MAX(CASE WHEN e.result_text IS NULL THEN e.delivered_at
                                                         ELSE e.closed_at END)) * 1000 AS SIGNED)
                          FROM wf_assistant_event e WHERE e.session_id=s.session_id AND e.event_kind=?) AS lastActivityAt
                FROM wf_assistant_session s
                JOIN wf_assistant_event first_msg ON first_msg.session_id=s.session_id AND first_msg.session_seq=1
                WHERE s.owner_id=? AND s.revoked_at IS NULL
                ORDER BY lastActivityAt DESC, s.session_id
                """, TEXT, owner);
        return Map.of("assistantAvailable", true, "modelUseAllowed", modelAllowed,
                "modelUseReason", modelPolicyReason(modelAllowed), "sessions", conversations);
    }

    @Transactional
    public boolean admit(Delivery d,String previousEvent) {
        var event=db.queryForMap("SELECT session_seq,admitted_at FROM wf_assistant_event WHERE event_id=? AND session_id=? AND event_kind=? AND closed_at IS NULL FOR UPDATE",
                d.eventId,d.sessionId,TEXT);
        if (event.get("admitted_at")!=null) return false;
        var prior=db.queryForList("""
                SELECT event_id FROM wf_assistant_event WHERE session_id=? AND session_seq<? AND admitted_at IS NOT NULL
                ORDER BY session_seq DESC LIMIT 1
                """,String.class,d.sessionId,event.get("session_seq"));
        if (!prior.equals(previousEvent==null ? List.of() : List.of(previousEvent))) return false;
        return db.update("UPDATE wf_assistant_event SET admitted_at=CURRENT_TIMESTAMP(6) WHERE event_id=? AND admitted_at IS NULL",
                d.eventId)==1;
    }

    List<Map<String,Object>> history(long owner,String session) {
        if (!db.queryForList("SELECT owner_id FROM wf_assistant_session WHERE session_id=? AND revoked_at IS NULL",Long.class,session).equals(List.of(owner))
                || permissions.loadIdentity(owner)==null) throw denied();
        return db.queryForList("""
                SELECT event_id AS eventId,input_id AS inputId,
                    input_text AS content,result_ref AS resultRef,
                    result_text AS reply,closed_at IS NOT NULL AS closed
                FROM wf_assistant_event e JOIN wf_assistant_session s ON s.session_id=e.session_id
                WHERE s.session_id=? AND s.owner_id=? AND s.revoked_at IS NULL AND e.event_kind=? ORDER BY e.session_seq
                """,session,owner,TEXT);
    }

    List<Delivery> pendingText() {
        return db.query("""
                SELECT e.event_id,e.session_id FROM wf_assistant_event e
                WHERE e.event_kind=? AND e.closed_at IS NULL AND NOT EXISTS (
                  SELECT 1 FROM wf_assistant_event p WHERE p.session_id=e.session_id AND p.closed_at IS NULL
                    AND p.session_seq<e.session_seq) ORDER BY e.delivered_at
                """,(rs,n)->new Delivery(rs.getString(1),rs.getString(2),TEXT),TEXT);
    }

    boolean startDelivery(Delivery d) {
        db.update("""
                UPDATE wf_assistant_event SET first_dispatch=CURRENT_TIMESTAMP(6),
                  expires_at=CURRENT_TIMESTAMP(6) + INTERVAL 180 SECOND WHERE event_id=? AND first_dispatch IS NULL AND closed_at IS NULL
                """,d.eventId);
        try {
            verify(d.eventId,d.sessionId,false);
            return true;
        } catch (ResponseStatusException unavailable) {
            storeResult(d,d.eventId+"/reply",null);
            return false;
        }
    }

    @Transactional
    public void acceptResult(Delivery d,String ref,String content) {
        if (!(d.eventId+"/reply").equals(ref)) throw denied();
        // Replays also work after a lost acknowledgement or expiration. A reference
        // alone never releases the saved content to the service.
        var current=db.queryForMap("SELECT result_ref FROM wf_assistant_event WHERE event_id=? AND session_id=? FOR UPDATE",
                d.eventId,d.sessionId);
        if (ref.equals(current.get("result_ref"))) return;
        try {
            if (!verify(d.eventId,d.sessionId,false).historyAllowed) content=modelPolicyReason(false);
        } catch (ResponseStatusException unavailable) { content=null; }
        storeResult(d,ref,content);
    }

    private void storeResult(Delivery d,String ref,String content) {
        db.update("""
                UPDATE wf_assistant_event SET result_ref=?,result_text=?,closed_at=CURRENT_TIMESTAMP(6)
                WHERE event_id=? AND session_id=? AND event_kind=? AND closed_at IS NULL
                """,ref,content,d.eventId,d.sessionId,TEXT);
    }

    boolean received(Delivery d) {
        return Boolean.TRUE.equals(db.queryForObject("""
                SELECT closed_at IS NOT NULL AND result_ref=? FROM wf_assistant_event WHERE event_id=? AND session_id=?
                """,Boolean.class,d.eventId+"/reply",d.eventId,d.sessionId));
    }

    private record Binding(String login,long owner,String cap,boolean closed,String kind) {}
    void finish(Delivery d) {
        db.update("UPDATE wf_assistant_event SET closed_at=CURRENT_TIMESTAMP(6) WHERE event_id=? AND session_id=? AND closed_at IS NULL",
                d.eventId(),d.sessionId());
    }
}
