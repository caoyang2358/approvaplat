package com.ruoyi.flowable.service.process;

import java.time.Instant;
import java.util.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

import com.ruoyi.common.exception.ServiceException;
import com.ruoyi.flowable.authorization.WorkflowProcessAccessService;
import com.ruoyi.flowable.domain.WfProcessDraft;
import com.ruoyi.flowable.domain.WorkflowProcessDraftStatus;
import com.ruoyi.flowable.domain.dto.WorkflowProcessDraftSubmitRequest;
import com.ruoyi.flowable.engine.WorkflowEngineOperations;
import com.ruoyi.flowable.identity.WorkflowCurrentIdentity;
import static com.ruoyi.flowable.service.process.AssistantReviewService.*;

/** A reserves. Only B can start and consume. C serializes with B on the same owned rows. */
@Service
public class AssistantSubmissionService {
    private static final org.slf4j.Logger log=org.slf4j.LoggerFactory.getLogger(AssistantSubmissionService.class);
    private final JdbcTemplate db;
    private final WorkflowEngineOperations engine;
    private final WorkflowProcessDraftService drafts;
    private final AssistantReviewService reviews;
    private final WorkflowProcessAccessService access;
    private final AssistantDraftTools tools;

    public AssistantSubmissionService(JdbcTemplate db, WorkflowEngineOperations engine, WorkflowProcessDraftService drafts,
            AssistantReviewService reviews, WorkflowProcessAccessService access, AssistantDraftTools tools) {
        this.db=db;
        this.engine=engine;
        this.drafts=drafts;
        this.reviews=reviews;
        this.access=access;
        this.tools=tools;
    }

    private static String uuid() { return UUID.randomUUID().toString(); }
    private static void one(int affected) {
        if (affected!=1) throw new IllegalStateException("Review transaction lost its binding");
    }

    public record Click(String session,String review,String presentation,String input) {}
    public record Registered(String event,boolean first) {}

    // Called by the logged-in endpoint inside A, with this user's session locked.
    public Registered register(long owner,String login,Click c,String recipient,List<String> scope) {
        return engine.writeAsCurrentUser(actor -> {
            var ids=db.queryForList("""
                    SELECT r.draft_id FROM wf_assistant_review r JOIN wf_assistant_review_presentation p
                    ON r.review_id=p.review_id WHERE r.owner_id=? AND r.session_id=? AND r.review_id=? AND p.presentation_id=?
                    """,String.class,owner,c.session(),c.review(),c.presentation());
            if (ids.size()!=1 || owner!=Long.parseLong(actor.userId())) throw invalid();
            var previous=db.queryForList("""
                    SELECT event_id,login_ref,presentation_id FROM wf_assistant_event
                    WHERE session_id=? AND input_id=? FOR UPDATE
                    """,c.session(),c.input());
            if (!previous.isEmpty()) {
                var e=previous.get(0);
                if (!login.equals(e.get("login_ref")) || !c.presentation().equals(e.get("presentation_id"))) throw invalid();
                return new Registered((String)e.get("event_id"),false);
            }
            var draft=drafts.lockForReview(ids.get(0),owner);
            var r=reviews.lock(owner,c.session(),c.review());
            String event=uuid();
            if (r.operation() == null) {
                if (!scope.contains("submit_reviewed")) throw invalid();
                drafts.requireActiveRevision(draft,r.revision());
                verify(actor,r,draft);
                String operation=uuid();
                one(db.update("""
                        UPDATE wf_assistant_review SET operation_id=? WHERE review_id=? AND operation_id IS NULL
                        AND invalidated_at IS NULL AND consumed_at IS NULL AND expires_at>CURRENT_TIMESTAMP(6)
                        """,operation,r.id()));
                one(db.update("""
                        INSERT INTO wf_assistant_submission_operation(operation_id,review_id,authorization_event_id,owner_id,draft_id)
                        VALUES(?,?,?,?,?)
                        """,operation,r.id(),event,owner,r.draft()));
            }
            one(db.update("""
                    INSERT INTO wf_assistant_event(event_id,session_id,input_id,login_ref,event_kind,recipient,
                      allow_list,tool_scope,expires_at,presentation_id,first_dispatch)
                    VALUES(?,?,?,?,'review_confirm',?,false,?,CURRENT_TIMESTAMP(6)+INTERVAL 180 SECOND,?,CURRENT_TIMESTAMP(6))
                    """,event,c.session(),c.input(),login,recipient,r.operation()==null ? String.join(",",scope) : "get_submission_result",c.presentation()));
            return new Registered(event,true);
        });
    }

    private void verify(WorkflowCurrentIdentity actor,Review r,WfProcessDraft draft) {
        if (!r.usable() || !r.expires().isAfter(Instant.now())) throw invalid();
        if (draft.revisionNo()!=r.revision()) throw new ServiceException("申请已更新",409).setSubCode("DRAFT_VERSION_CONFLICT");
        if (!r.matches(draft,reviews.inspect(actor,draft)))
            throw new ServiceException("审阅内容已变化",409).setSubCode("REVIEW_CONTENT_CHANGED");
    }

    /** A single, committed claim before any Python business POST. No recovery can reset it. */
    @Transactional
    public Map<String,Object> claim(long owner,String session,String event) {
        var rows=db.queryForList("""
                SELECT r.operation_id,r.review_id,o.authorization_event_id
                FROM wf_assistant_event e JOIN wf_assistant_review_presentation p ON e.presentation_id=p.presentation_id
                JOIN wf_assistant_review r ON r.review_id=p.review_id AND r.session_id=e.session_id
                JOIN wf_assistant_submission_operation o ON o.operation_id=r.operation_id AND o.review_id=r.review_id
                WHERE r.owner_id=? AND e.event_id=? AND e.session_id=? AND e.event_kind='review_confirm'
                AND e.closed_at IS NULL AND e.admitted_at IS NULL FOR UPDATE
                """,owner,event,session);
        if (rows.size()!=1) return Map.of();
        var row=rows.get(0);
        one(db.update("UPDATE wf_assistant_event SET admitted_at=CURRENT_TIMESTAMP(6) WHERE event_id=? AND admitted_at IS NULL",event));
        Object o=row.get("operation_id");
        if (!event.equals(row.get("authorization_event_id"))) return Map.of("operationId",o);
        if (db.update("""
                UPDATE wf_assistant_submission_operation SET claimed_at=CURRENT_TIMESTAMP(6)
                WHERE operation_id=? AND outcome='reserved' AND claimed_at IS NULL
                """,o)!=1) return Map.of();
        return Map.of("operationId",o,"authorizationEventRef",event,"reviewId",row.get("review_id"));
    }

    private record Locked(WfProcessDraft draft,Review review,Map<String,Object> op) {}

    private Locked lock(long owner,String draftId,String reviewId,String operation) {
        var draft=drafts.lockForReview(draftId,owner);
        String session=db.queryForObject("SELECT session_id FROM wf_assistant_review WHERE review_id=? AND owner_id=?",
                String.class,reviewId,owner);
        var r=reviews.lock(owner,session,reviewId);
        if (!draftId.equals(r.draft()) || !operation.equals(r.operation())) throw invalid();
        var op=db.queryForMap("""
                SELECT o.* FROM wf_assistant_submission_operation o JOIN wf_assistant_event e
                ON e.event_id=o.authorization_event_id JOIN wf_assistant_review_presentation p ON p.presentation_id=e.presentation_id
                WHERE o.operation_id=? AND o.owner_id=? AND o.review_id=? AND o.draft_id=? AND p.review_id=o.review_id
                  AND e.session_id=? AND e.event_kind='review_confirm' FOR UPDATE
                """,operation,owner,reviewId,draftId,session);
        return new Locked(draft,r,op);
    }

    public Map<String,Object> submit(long owner,String session,String event,Map<String,Object> args,boolean maySee) {
        String o=(String)args.get("operationId"), id=(String)args.get("reviewId");
        if (!event.equals(args.get("authorizationEventRef"))) return error("AUTHORIZATION_INVALID");
        var rows=db.queryForList("""
                SELECT r.draft_id FROM wf_assistant_review r JOIN wf_assistant_submission_operation o
                  ON r.operation_id=o.operation_id AND r.review_id=o.review_id
                WHERE r.owner_id=? AND r.session_id=? AND r.review_id=? AND o.operation_id=?
                  AND o.authorization_event_id=? AND o.claimed_at IS NOT NULL
                """,String.class,owner,session,id,o,event);
        if (rows.size()!=1) return error("OPERATION_BINDING_CONFLICT");
        String draftId=rows.get(0);
        Map<String,Object> receipt;
        try {
            receipt=engine.writeAsCurrentUser(actor -> {
                var b=lock(owner,draftId,id,o);
                if (!"reserved".equals(b.op.get("outcome"))) return terminal(b.op,maySee,true);
                if (b.draft.draftStatus()!=WorkflowProcessDraftStatus.ACTIVE) return error("SUBMIT_UNAVAILABLE");
                verify(actor,b.review,b.draft);
                var snapshot=drafts.readMap(b.review.snapshot());
                @SuppressWarnings("unchecked") var values=(Map<String,Object>)snapshot.get("variables");
                log.info("assistant formal start event={}",event);
                var result=drafts.startLocked(actor,b.draft,new WorkflowProcessDraftSubmitRequest(
                        b.review.revision(),(String)snapshot.get("businessKey"),values,Map.of()));
                one(db.update("""
                        UPDATE wf_assistant_review SET consumed_at=CURRENT_TIMESTAMP(6)
                        WHERE review_id=? AND operation_id=? AND consumed_at IS NULL AND invalidated_at IS NULL
                        """,id,o));
                one(db.update("""
                        UPDATE wf_assistant_submission_operation SET outcome='succeeded',instance_id=?,resolved_at=CURRENT_TIMESTAMP(6)
                        WHERE operation_id=? AND outcome='reserved'
                        """,result.processInstanceId(),o));
                return Map.<String,Object>of("outcome","succeeded","operationId",o,"instanceId",result.processInstanceId());
            });
        } catch (ServiceException failure) {
            // Never turn an infrastructure failure or a rollback alone into a terminal refusal.
            String reason=switch(Objects.toString(failure.getSubCode(),"")) {
                case "REVIEW_INVALID","DRAFT_VERSION_CONFLICT","REVIEW_CONTENT_CHANGED","STARTER_SELECTION_REQUIRED" -> failure.getSubCode();
                case "REVIEW_CONTENT_UNAVAILABLE","DRAFT_SNAPSHOT_MISMATCH" -> "REVIEW_CONTENT_CHANGED";
                case "PROCESS_DEFINITION_VERSION_EXPIRED","DRAFT_DEFINITION_VERSION_EXPIRED" -> "PROCESS_DEFINITION_VERSION_EXPIRED";
                case "DRAFT_DEFINITION_UNAVAILABLE","PROCESS_DEFINITION_UNAVAILABLE" -> "PROCESS_DEFINITION_UNAVAILABLE";
                default -> Integer.valueOf(403).equals(failure.getCode()) ? "SUBMISSION_FORBIDDEN" : null;
            };
            if (reason==null) throw failure;
            return engine.writeAsCurrentUser(actor -> finish(lock(owner,draftId,id,o),reason,maySee));
        }
        if ("succeeded".equals(receipt.get("outcome"))) {
            if (!maySee) return error("PERMISSION_DENIED");
            access.requireReadableInstance((String)receipt.get("instanceId"));
        }
        return receipt;
    }

    private Map<String,Object> finish(Locked b,String refusal,boolean maySee) {
        String o=b.review.operation();
        if (!"reserved".equals(b.op.get("outcome"))) return terminal(b.op,maySee,refusal!=null);
        // All platform starts CAS this same locked row. Never infer a foreign winner from an absent receipt.
        if (b.draft.draftStatus()!=WorkflowProcessDraftStatus.ACTIVE || b.draft.submittedProcessInstanceId()!=null
                || !b.review.usable()) return error(refusal==null?"QUERY_UNAVAILABLE":"SUBMIT_UNAVAILABLE");
        String outcome=refusal==null?"confirmed_not_started":"rejected";
        String message=refusal==null?"已封闭原操作，确认未发起":"本次未发起，请核对申请后重新审阅";
        one(db.update("""
                UPDATE wf_assistant_review SET invalidated_at=CURRENT_TIMESTAMP(6)
                WHERE review_id=? AND consumed_at IS NULL AND invalidated_at IS NULL
                """,b.review.id()));
        one(db.update("""
                UPDATE wf_assistant_submission_operation SET outcome=?,result_code=?,message=?,resolved_at=CURRENT_TIMESTAMP(6)
                WHERE operation_id=? AND outcome='reserved'
                """,outcome,refusal,message,o));
        return refusal==null ? Map.of("outcome",outcome,"operationId",o,"reason",message)
                : Map.of("outcome",outcome,"operationId",o,"code",refusal,"message",message);
    }

    private Map<String,Object> terminal(Map<String,Object> op,boolean maySee,boolean submit) {
        String outcome=(String)op.get("outcome"), o=(String)op.get("operation_id");
        return switch(outcome) {
            case "succeeded","superseded" -> {
                if (!maySee) yield error("PERMISSION_DENIED");
                String instance=(String)op.get("instance_id");
                access.requireReadableInstance(instance);
                yield Map.of("operationId",o,"outcome",outcome,"instanceId",instance);
            }
            case "rejected" -> Map.of("operationId",o,"outcome",outcome,"code",op.get("result_code"),"message",op.get("message"));
            case "confirmed_not_started" -> submit ? error("AUTHORIZATION_INVALID") :
                    Map.of("operationId",o,"outcome",outcome,"reason",op.get("message"));
            default -> Map.of("operationId",o,"outcome","pending","reason","登记后尚未取得提交终局");
        };
    }

    /** A draft is a locator, never a credential. An unqualified historical question must be unambiguous. */
    public Map<String,Object> locate(long owner,String draft,String review,boolean openOnly) {
        var rows=db.queryForList("""
                SELECT review_id AS reviewId,operation_id AS operationId FROM wf_assistant_review
                WHERE owner_id=? AND draft_id=? AND operation_id IS NOT NULL AND (? IS NULL OR review_id=?)
                  AND (?=false OR (invalidated_at IS NULL AND consumed_at IS NULL))
                LIMIT 2
                """,owner,draft,review,review,openOnly);
        if (rows.size() > 1) return Map.of("ambiguous",true);
        if (!rows.isEmpty()) return rows.get(0);
        // A positive, current unreserved review can explain a read. Only the locked write gate can allow edits.
        if (!openOnly && !db.queryForList("""
                SELECT 1 FROM wf_assistant_review r JOIN wf_process_draft d ON d.draft_id=r.draft_id
                WHERE r.owner_id=? AND d.owner_user_id=r.owner_id AND d.draft_id=? AND d.draft_status='ACTIVE'
                  AND r.revision_no=d.revision_no AND r.operation_id IS NULL AND (? IS NULL OR r.review_id=?)
                  AND NOT EXISTS (SELECT 1 FROM wf_assistant_review other WHERE other.draft_id=d.draft_id
                                  AND other.operation_id IS NOT NULL)
                LIMIT 1
                """,owner,draft,review,review).isEmpty()) return Map.of("reviewOnly",true);
        return Map.of();
    }

    public Map<String,Object> close(AssistantDraftTools.Request request,boolean maySee) {
        var args=request.args();
        return tools.write(request,actor -> {
            var b=lock(Long.parseLong(actor.userId()),(String)args.get("draftId"),
                    (String)args.get("reviewId"),(String)args.get("operationId"));
            if ("reserved".equals(b.op.get("outcome")))
                reviews.requireCurrentForm(actor,b.draft);
            return finish(b,null,maySee);
        });
    }

    public static Map<String,Object> error(String code) {
        return Map.of("error",Map.of("code",code,"message","无法核实本次操作，请核对本人申请"));
    }

    @Transactional(readOnly=true,isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> result(long owner,String operation,boolean maySee) {
        var rows=db.queryForList("""
                SELECT o.*,p.presentation_id AS shown,d.submitted_process_instance_id AS linked,
                    r.consumed_at,r.invalidated_at,d.draft_status
                FROM wf_assistant_review r LEFT JOIN wf_assistant_submission_operation o
                  ON o.operation_id=r.operation_id AND o.review_id=r.review_id AND o.owner_id=r.owner_id AND o.draft_id=r.draft_id
                LEFT JOIN wf_assistant_event e ON e.event_id=o.authorization_event_id
                   AND e.event_kind='review_confirm' AND e.session_id=r.session_id
                LEFT JOIN wf_assistant_review_presentation p ON p.presentation_id=e.presentation_id AND p.review_id=r.review_id
                LEFT JOIN wf_process_draft d ON d.draft_id=r.draft_id AND d.owner_user_id=r.owner_id
                WHERE r.operation_id=? AND r.owner_id=?
                """,operation,owner);
        if (rows.isEmpty()) return error("OPERATION_UNAVAILABLE");
        var op=rows.get(0);
        boolean consistent=op.get("shown")!=null && switch ((String)op.get("outcome")) {
            case "succeeded" -> op.get("consumed_at")!=null && (op.get("draft_status")==null
                    || "SUBMITTED".equals(op.get("draft_status")) && op.get("instance_id").equals(op.get("linked")));
            case "reserved" -> "ACTIVE".equals(op.get("draft_status")) && op.get("linked")==null
                    && op.get("consumed_at")==null && op.get("invalidated_at")==null;
            case "rejected","confirmed_not_started" -> op.get("invalidated_at")!=null && op.get("consumed_at")==null;
            case "superseded" -> op.get("instance_id").equals(op.get("linked")) && op.get("consumed_at")==null;
            default -> false;
        };
        if (!consistent)
            return Map.of("operationId",operation,"outcome","unknown","reason","原申请记录未能相互核实");
        return terminal(op,maySee,false);
    }
}
