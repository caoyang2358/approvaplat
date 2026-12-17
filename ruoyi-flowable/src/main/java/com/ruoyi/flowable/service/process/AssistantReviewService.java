package com.ruoyi.flowable.service.process;

import java.time.Instant;
import java.util.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import tools.jackson.databind.SerializationFeature;
import tools.jackson.databind.json.JsonMapper;
import com.ruoyi.common.exception.ServiceException;
import com.ruoyi.flowable.domain.WfProcessDraft;
import com.ruoyi.flowable.identity.WorkflowCurrentIdentity;

/** All checks run under the caller's deployment and owned draft locks. */
@Service
public class AssistantReviewService {
    static final JsonMapper JSON = JsonMapper.builder().enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS).build();
    private final JdbcTemplate db;
    private final WorkflowProcessDraftService drafts;
    private final WorkflowProcessDefinitionQueryService definitions;
    private final WorkflowStartVariableValidator validator;
    private final AssistantDraftTools tools;
    private final int minutes;

    public AssistantReviewService(JdbcTemplate db, WorkflowProcessDraftService drafts,
            WorkflowProcessDefinitionQueryService definitions, WorkflowStartVariableValidator validator,
            AssistantDraftTools tools, @Value("${assistant.review-minutes:30}") int minutes) {
        this.db=db;
        this.drafts=drafts;
        this.definitions=definitions;
        this.validator=validator;
        this.tools=tools;
        if (minutes<=0) throw new IllegalArgumentException("Invalid review lifetime");
        this.minutes=minutes;
    }

    record Content(String submission, String display, List<Map<String,String>> issues) {}

    void requireCurrentForm(WorkflowCurrentIdentity actor,WfProcessDraft draft) {
        new AssistantForm(definitions.loadDraftFormInCurrentTransaction(actor,draft).form(),validator);
    }

    Content inspect(WorkflowCurrentIdentity actor, WfProcessDraft draft) {
        var loaded=definitions.loadDraftFormInCurrentTransaction(actor,draft);
        var form=new AssistantForm(loaded.form(),validator);
        var values=drafts.readMap(draft.formValues());
        if (!drafts.readMap(draft.multiInstanceUserIds()).isEmpty()
                || !db.queryForList("SELECT 1 FROM wf_attachment WHERE draft_id=? LIMIT 1 FOR UPDATE",
                        draft.draftId()).isEmpty()) throw AssistantForm.incomplete();
        var fields=new ArrayList<Map<String,Object>>();
        var issues=form.reviewFields(values,fields);
        var display=new LinkedHashMap<String,Object>();
        display.put("processName",draft.processName());
        display.put("businessKey",draft.businessKey());
        display.put("fields",fields);
        display.put("includedFiles",List.of());
        display.put("excludedFiles",List.of());
        display.put("afterSubmitRetentionSeconds",null);
        if (!issues.isEmpty()) return new Content(null,null,issues);
        var snapshot=new LinkedHashMap<String,Object>();
        try {
            var normalized=validator.validateForStart(loaded.parseFormRoot(),values);
            snapshot.put("variables",normalized.variables());
        } catch (ServiceException e) {
            if (!Integer.valueOf(400).equals(e.getCode()) || e.getSubCode()!=null) throw e;
            return new Content(null,null,List.of(Map.of("code","INVALID_VALUE","reason","请检查申请字段及格式")));
        }
        snapshot.put("businessKey",draft.businessKey());
        snapshot.put("formHash",draft.formSnapshotSha256());
        return new Content(JSON.writeValueAsString(snapshot),JSON.writeValueAsString(display),issues);
    }

    record Review(String id,String draft,long revision,String deployment,String definition,
                  String snapshot,String display,Instant expires,boolean usable,String operation) {
        Map<String,Object> card() {
            return Map.of("ready",true,"reviewId",id,"draftId",draft,"revision",revision,
                    "expiresAt",expires.toString(),"display",JSON.readValue(display,Map.class));
        }
        boolean matches(WfProcessDraft current,Content actual) {
            return revision==current.revisionNo() && deployment.equals(current.deploymentId())
                    && definition.equals(current.processDefinitionId()) && snapshot.equals(actual.submission())
                    && display.equals(actual.display());
        }
    }

    private static final String SELECT = """
            SELECT review_id,draft_id,revision_no,deployment_id,definition_id,submission_snapshot,display_snapshot,
              expires_at,invalidated_at IS NULL AND consumed_at IS NULL AS usable,operation_id
            FROM wf_assistant_review WHERE owner_id=? AND session_id=?
            """;

    static Review row(java.sql.ResultSet rs,int n) throws java.sql.SQLException {
        return new Review(rs.getString(1),rs.getString(2),rs.getLong(3),rs.getString(4),rs.getString(5),
                rs.getString(6),rs.getString(7),rs.getTimestamp(8).toInstant(),rs.getBoolean(9),rs.getString(10));
    }

    Review lock(long owner,String session,String id) {
        var rows=db.query(SELECT+" AND review_id=? FOR UPDATE",AssistantReviewService::row,owner,session,id);
        if (rows.isEmpty()) throw invalid();
        return rows.get(0);
    }

    static ServiceException invalid() {
        return new ServiceException("该审阅卡已不可用，请核对原申请后重新审阅",409).setSubCode("REVIEW_INVALID");
    }

    public void attachCards(long owner,String session,List<Map<String,Object>> messages,boolean canSubmit) {
        var byEvent=new HashMap<String,List<Map<String,Object>>>();
        // Only previously delivered UI facts. Never join or poll operation outcomes from history.
        db.query("""
                SELECT w.event_id,r.review_id,w.result_json,r.operation_id IS NOT NULL AS clicked,
                  (r.invalidated_at IS NULL AND r.consumed_at IS NULL AND r.expires_at>CURRENT_TIMESTAMP(6)
                   AND d.revision_no=r.revision_no AND d.draft_status='ACTIVE') AS valid,
                  (SELECT e.click_feedback FROM wf_assistant_event e JOIN wf_assistant_review_presentation p
                   ON p.presentation_id=e.presentation_id WHERE p.review_id=r.review_id AND e.click_feedback IS NOT NULL
                   ORDER BY JSON_UNQUOTE(e.click_feedback->'$.outcome')='pending',e.delivered_at DESC LIMIT 1) AS feedback
                FROM wf_assistant_write_receipt w JOIN wf_assistant_review r
                  ON r.review_id=JSON_UNQUOTE(JSON_EXTRACT(w.result_json,'$.reviewId'))
                LEFT JOIN wf_process_draft d ON d.draft_id=r.draft_id AND d.owner_user_id=r.owner_id
                WHERE w.tool='prepare_review' AND w.owner_id=? AND w.session_id=? AND r.session_id=w.session_id
                  AND r.owner_id=w.owner_id
                """,rs -> {
                    var card=new LinkedHashMap<String,Object>();
                    card.put("content",JSON.readTree(rs.getString("result_json")));
                    card.put("clicked",rs.getBoolean("clicked"));
                    card.put("valid",canSubmit && rs.getBoolean("valid"));
                    String feedback=rs.getString("feedback");
                    if (feedback!=null) {
                        // Re-display only delivered conclusions. Instance access is checked on explicit requests.
                        var delivered=JSON.readValue(feedback,Map.class);
                        delivered.remove("instanceId");
                        card.put("feedback",delivered);
                    }
                    byEvent.computeIfAbsent(rs.getString("event_id"),k->new ArrayList<>()).add(card);
                },owner,session);
        for (var message:messages) {
            var cards=byEvent.get(message.get("eventId"));
            if (cards!=null) message.put("cards",cards);
        }
    }

    public Map<String,Object> present(long owner,String session,String id,String input) {
        var r=lock(owner,session,id);
        if (r.operation()==null && (!r.usable() || !r.expires().isAfter(Instant.now()))) throw invalid();
        db.update("""
                INSERT INTO wf_assistant_review_presentation(presentation_id,review_id,input_id)
                VALUES(?,?,?) ON DUPLICATE KEY UPDATE input_id=input_id
                """,UUID.randomUUID().toString(),id,input);
        return Map.of("presentationEventId",db.queryForObject("""
                SELECT presentation_id FROM wf_assistant_review_presentation WHERE review_id=? AND input_id=?
                """,String.class,id,input));
    }

    public Map<String,Object> prepare(AssistantDraftTools.Request request) {
        return tools.write(request,actor -> {
            var args=request.args();
            if (args.get("exclusions") instanceof List<?> files && !files.isEmpty())
                return Map.of("error",Map.of("code","EXCLUSION_INVALID","message","当前无法核实排除依据"));
            long owner=Long.parseLong(actor.userId());
            String id=(String)args.get("draftId");
            long revision=new java.math.BigDecimal(args.get("expectedRevision").toString()).longValueExact();
            var draft=drafts.lockForReview(id,owner);
            drafts.requireActiveRevision(draft,revision);
            var content=inspect(actor,draft);
            if (!content.issues().isEmpty())
                return Map.of("ready",false,"draftId",id,"revision",revision,"issues",content.issues());
            var existing=db.query(SELECT+"""
                     AND draft_id=? AND revision_no=? AND operation_id IS NULL
                     AND invalidated_at IS NULL AND consumed_at IS NULL AND expires_at>CURRENT_TIMESTAMP(6) FOR UPDATE
                    """,AssistantReviewService::row,owner,request.session(),id,revision);
            for (var r:existing) {
                if (r.matches(draft,content)) return r.card();
                db.update("UPDATE wf_assistant_review SET invalidated_at=CURRENT_TIMESTAMP(6) WHERE review_id=?",r.id());
            }
            String review=UUID.randomUUID().toString();
            db.update("""
                    INSERT INTO wf_assistant_review(review_id,owner_id,session_id,source_event_id,draft_id,revision_no,
                        deployment_id,definition_id,submission_snapshot,display_snapshot,expires_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP(6)+INTERVAL ? MINUTE)
                    """,review,owner,request.session(),request.event(),id,revision,draft.deploymentId(),
                    draft.processDefinitionId(),content.submission(),content.display(),minutes);
            return lock(owner,request.session(),review).card();
        });
    }
}
