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
    static final String CLIENT = "approvaplat-assistant";
    record Delivery(String eventId, String sessionId, String eventKind) {}
    record Access(LoginUser employee, Delivery delivery, boolean canList, String authRef, String fingerprint,
                  boolean historyAllowed) {
        Map<String,Object> view() {
            return Map.of("authContextRef", authRef, "scopeFingerprint", fingerprint, "historyAllowed", historyAllowed,
                    "allowedMcp", canList ? List.of(TOOL) : List.of(), "allowedPurposes", List.of(), "controlEndpoints", List.of());
        }
    }
    private final JdbcTemplate db;
    private final TokenService tokens;
    private final SysPermissionService permissions;
    private final String incoming;
    private final boolean historyPolicy;

    AssistantAccess(JdbcTemplate db, TokenService tokens, SysPermissionService permissions,
            @Value("${assistant.client-key}") String incoming, @Value("${assistant.delivery-key}") String outgoing,
            @Value("${assistant.history-allowed:false}") boolean historyPolicy) {
        if (incoming.length() < 32 || outgoing.length() < 32 || incoming.equals(outgoing)) {
            throw new IllegalArgumentException("Configure distinct assistant service keys of at least 32 characters");
        }
        this.db = db;
        this.tokens = tokens;
        this.permissions = permissions;
        this.incoming = incoming;
        this.historyPolicy = historyPolicy;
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
    static ResponseStatusException denied() { return new ResponseStatusException(HttpStatus.FORBIDDEN); }

    public String createSession(long owner) {
        for (int attempt=0; attempt<4; attempt++) {
            String id = IdUtils.randomUUID();
            try {
                db.update("INSERT INTO wf_assistant_session(session_id,owner_id) VALUES(?,?)", id, owner);
                return id;
            } catch (DuplicateKeyException collision) {
                if (attempt == 3) throw collision;
            }
        }
        throw new IllegalStateException();
    }

    @Transactional
    public Delivery assign(LoginUser login, String session, String input) {
        var owners = db.queryForList("SELECT owner_id FROM wf_assistant_session WHERE session_id=? FOR UPDATE", Long.class, session);
        if (!owners.equals(List.of(login.getUserId()))) throw denied();
        var previous = db.queryForList("SELECT event_id,login_ref FROM wf_assistant_event WHERE session_id=? AND input_id=?", session, input);
        if (!previous.isEmpty()) {
            var row = previous.get(0);
            if (!login.getToken().equals(row.get("login_ref"))) throw denied();
            return new Delivery((String)row.get("event_id"), session, "list_startable_processes");
        }
        LoginUser current = permissions.loadIdentity(login.getUserId());
        if (current == null) throw denied();
        String event = IdUtils.randomUUID();
        db.update("""
                INSERT INTO wf_assistant_event(event_id,session_id,input_id,login_ref,event_kind,recipient,allow_list,expires_at)
                VALUES(?,?,?,?,?,?,?,CURRENT_TIMESTAMP(6) + INTERVAL 180 SECOND)
                """, event, session, input, login.getToken(), TOOL, CLIENT, mayList(current));
        return new Delivery(event, session, TOOL);
    }

    public Access verify(String event, String session, boolean allowClosed) {
        var records = db.query("""
                SELECT e.login_ref,s.owner_id,e.allow_list,e.closed_at FROM wf_assistant_event e
                JOIN wf_assistant_session s ON s.session_id=e.session_id
                WHERE e.event_id=? AND s.session_id=? AND e.recipient=? AND e.event_kind=?
                  AND CURRENT_TIMESTAMP(6)<e.expires_at
                """, (rs,n) -> new Binding(rs.getString(1),rs.getLong(2),rs.getBoolean(3),rs.getTimestamp(4)!=null),
                event,session,CLIENT,TOOL);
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
        boolean allowed=row.cap && mayList(current);
        return new Access(current,new Delivery(event,session,TOOL),allowed,
                ref(String.join("|",Long.toString(row.owner),row.login,session,CLIENT,"approval-mcp")),
                ref(allowed ? TOOL : ""),historyPolicy);
    }

    Access verifyFinish(String event, String session) {
        Integer matches = db.queryForObject("""
                SELECT COUNT(*) FROM wf_assistant_event e
                JOIN wf_assistant_session s ON s.session_id=e.session_id
                WHERE e.event_id=? AND s.session_id=? AND e.recipient=? AND e.event_kind=?
                """, Integer.class,event,session,CLIENT,TOOL);
        if (matches == null || matches != 1) throw denied();
        return new Access(null,new Delivery(event,session,TOOL),false,"","",false);
    }
    private record Binding(String login,long owner,boolean cap,boolean closed) {}
    void finish(Delivery d) {
        db.update("UPDATE wf_assistant_event SET closed_at=CURRENT_TIMESTAMP(6) WHERE event_id=? AND session_id=? AND closed_at IS NULL",
                d.eventId(),d.sessionId());
    }
}
