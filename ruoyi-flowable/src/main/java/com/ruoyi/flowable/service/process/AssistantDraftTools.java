package com.ruoyi.flowable.service.process;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.*;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.SerializationFeature;
import tools.jackson.databind.json.JsonMapper;
import com.ruoyi.common.exception.ServiceException;
import com.ruoyi.flowable.domain.dto.WorkflowProcessDraftCreateRequest;
import com.ruoyi.flowable.domain.dto.WorkflowProcessDraftQueryDto;
import com.ruoyi.flowable.domain.dto.WorkflowProcessFormQueryDto;
import com.ruoyi.flowable.engine.WorkflowEngineOperations;
import com.ruoyi.flowable.identity.WorkflowCurrentIdentity;
import com.ruoyi.flowable.service.attachment.WorkflowAttachmentService;

/** MCP adapts signed business arguments. Ownership and writes stay in the workflow transaction. */
@Service
public class AssistantDraftTools {
    private final WorkflowProcessDefinitionQueryService definitions;
    private final WorkflowProcessDraftService drafts;
    private final WorkflowStartVariableValidator validator;
    private final WorkflowAttachmentService attachments;
    private final WorkflowEngineOperations engine;
    private final JdbcTemplate db;
    private static final JsonMapper JSON = JsonMapper.builder()
            .enable(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS).build();

    public AssistantDraftTools(WorkflowProcessDefinitionQueryService definitions, WorkflowProcessDraftService drafts,
            WorkflowStartVariableValidator validator, WorkflowAttachmentService attachments,
            WorkflowEngineOperations engine, JdbcTemplate db) {
        this.definitions=definitions;
        this.drafts=drafts;
        this.validator=validator;
        this.attachments=attachments;
        this.engine=engine;
        this.db=db;
    }

    @Transactional(readOnly=true, isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> read(String tool, Map<String,Object> args) {
        return switch (tool) {
            case "describe_start_form" -> {
                var form = definitions.getProcessForm(new WorkflowProcessFormQueryDto(
                        (String)args.get("definitionId"),(String)args.get("deploymentId"),null));
                yield Map.of("definitionId",form.definitionId(),"deploymentId",form.deploymentId(),
                        "fields",new AssistantForm(form,validator).describe());
            }
            case "list_my_drafts" -> list(args);
            case "read_my_draft" -> {
                var draft = drafts.get((String)args.get("draftId"), true);
                yield new AssistantForm(draft.formSnapshot(),validator).detail(draft,attachments);
            }
            default -> throw new IllegalArgumentException(tool);
        };
    }

    private Map<String,Object> list(Map<String,Object> args) {
        try {
            var filter = new WorkflowProcessDraftQueryDto((String)args.get("processName"),
                    instant(args.get("updatedAfter")),instant(args.get("updatedBefore")));
            var rows = drafts.assistantSummaries(filter);
            var items = rows.stream().map(row -> Map.of("draftId",row.draftId(),"processName",row.processName(),
                    "revision",row.revisionNo(),"editable",row.editable(),"updatedAt",row.updateTime().toString())).toList();
            return Map.of("items",items,"total",items.size());
        } catch (DateTimeParseException invalid) {
            return error("INVALID_FILTER","请检查草稿更新时间");
        }
    }

    private static Instant instant(Object value) {
        return value == null ? null : java.time.OffsetDateTime.parse((String)value).toInstant();
    }

    public record Request(String session, String event, String tool, Map<String,Object> args) {
        byte[] key() { return digest(((String)args.get("requestKey")).getBytes(StandardCharsets.UTF_8)); }
        byte[] payload() { return digest(JSON.writeValueAsBytes(args)); }
    }

    private static byte[] digest(byte[] value) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(value);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static final String LOOKUP = """
            SELECT session_id,event_id,request_hash,result_json FROM wf_assistant_write_receipt
            WHERE owner_id=? AND tool=? AND key_hash=?
            """;

    @Transactional(readOnly=true, isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> receipt(long owner, Request request) {
        return lookup(owner,request,false);
    }

    @SuppressWarnings("unchecked")
    private Map<String,Object> lookup(long owner, Request request, boolean replay) {
        var rows = db.queryForList(replay ? LOOKUP+" FOR UPDATE" : LOOKUP,owner,request.tool(),request.key());
        if (rows.isEmpty()) return Map.of();
        var row = rows.get(0);
        if (!request.session().equals(row.get("session_id")) || !request.event().equals(row.get("event_id"))
                || !MessageDigest.isEqual(request.payload(),(byte[])row.get("request_hash"))) {
            return replay ? error("REQUEST_KEY_CONFLICT","原请求与本次操作不一致") : Map.of();
        }
        return JSON.readValue((String)row.get("result_json"),Map.class);
    }

    public Map<String,Object> write(Request request) {
        return write(request, actor -> apply(actor,request.tool(),request.args()));
    }

    public Map<String,Object> write(Request request,
            java.util.function.Function<WorkflowCurrentIdentity,Map<String,Object>> action) {
        return engine.writeAsCurrentUser(actor -> {
            long owner = Long.parseLong(actor.userId());
            try {
                db.update("""
                        INSERT INTO wf_assistant_write_receipt
                        (owner_id,tool,key_hash,session_id,event_id,request_hash) VALUES(?,?,?,?,?,?)
                        """,owner,request.tool(),request.key(),request.session(),request.event(),request.payload());
            } catch (DuplicateKeyException duplicate) {
                // A locking read sees the committed winner even after an earlier RR snapshot.
                return lookup(owner,request,true);
            }
            Map<String,Object> result;
            try {
                result = action.apply(actor);
            } catch (ServiceException failure) {
                // Only domain rejections before any draft effect can close this key.
                result = rejection(request.tool(),failure);
                if (result == null) throw failure;
            }
            if (db.update("""
                    UPDATE wf_assistant_write_receipt SET result_json=?
                    WHERE owner_id=? AND tool=? AND key_hash=?
                    """,JSON.writeValueAsString(result),owner,request.tool(),request.key()) != 1)
                throw new IllegalStateException("Missing draft receipt");
            return result;
        });
    }

    @SuppressWarnings("unchecked")
    private Map<String,Object> apply(WorkflowCurrentIdentity actor, String tool, Map<String,Object> args) {
        if ("create_draft".equals(tool)) {
            // No trusted conversational upload source exists until T4.
            if (args.containsKey("files")) return error("FILE_INVALID","未取得本次申请的有效上传凭据");
            var fields = (Map<String,Object>)args.getOrDefault("fields",Map.of());
            String key = (String)args.get("businessKey");
            String definition = (String)args.get("definitionId");
            var input = new WorkflowProcessDraftCreateRequest(definition,key,fields,Map.of());
            var draft = drafts.createInTransaction(actor,definition,key==null ? null : key.trim(),
                    input,(String)args.get("deploymentId"));
            return Map.of("draftId",draft.draftId(),"revision",draft.revisionNo());
        }
        if (!"patch_draft".equals(tool)) throw new IllegalArgumentException(tool);
        var changes = (Map<String,Object>)args.get("changes");
        var fields = new LinkedHashMap<>((Map<String,Object>)changes.getOrDefault("fields",Map.of()));
        for (String name : (List<String>)changes.getOrDefault("clearFields",List.of())) {
            if (fields.containsKey(name)) return error("INVALID_ARGUMENT","同一字段不能同时赋值和清空");
            fields.put(name,null);
        }
        String id;
        long revision;
        try {
            id = UUID.fromString((String)args.get("draftId")).toString();
            revision = new java.math.BigDecimal(args.get("expectedRevision").toString()).longValueExact();
        } catch (IllegalArgumentException | ArithmeticException invalid) {
            return error("INVALID_ARGUMENT","请检查草稿标识和版本");
        }
        long saved = drafts.patchInTransaction(actor,id,revision,fields,changes.containsKey("businessKey"),
                (String)changes.get("businessKey"));
        return Map.of("draftId",id,"revision",saved);
    }

    public static Map<String,Object> rejection(String tool,ServiceException failure) {
        if (Integer.valueOf(403).equals(failure.getCode())) return error("PERMISSION_DENIED","当前无权执行该操作");
        String code = Objects.toString(failure.getSubCode(),"");
        if ("list_my_drafts".equals(tool)) {
            if ("QUERY_TOO_BROAD".equals(code)) return error(code,"请按名称或更新时间缩小查询范围");
            if ("FORM_SNAPSHOT_INVALID".equals(code) || "RESULT_INCOMPLETE".equals(code))
                return error("RESULT_INCOMPLETE","无法核实完整草稿集合");
            if (Integer.valueOf(400).equals(failure.getCode())) return error("INVALID_FILTER","请检查筛选条件");
            return null;
        }
        return switch (code) {
            case "REVIEW_CONTENT_UNAVAILABLE" -> error(code,"无法完整核实申请内容或附件，请通过原平台检查");
            case "DRAFT_NOT_FOUND" -> error(code,"没有找到可操作的本人草稿");
            case "DRAFT_STATE_CONFLICT" -> error(code,"当前草稿状态不允许修改");
            case "DRAFT_VERSION_CONFLICT" -> error(code,"草稿版本已变化，本次修改未保存");
            case "PROCESS_DEFINITION_RELATION_CONFLICT" -> error(code,"定义与部署不匹配");
            case "DRAFT_DEFINITION_VERSION_EXPIRED","PROCESS_DEFINITION_VERSION_EXPIRED" ->
                error("PROCESS_DEFINITION_VERSION_EXPIRED","流程版本已更新，请重新选择流程");
            case "DRAFT_DEFINITION_UNAVAILABLE","PROCESS_DEFINITION_UNAVAILABLE" ->
                error("PROCESS_DEFINITION_UNAVAILABLE","该流程当前不可用");
            case "DRAFT_SNAPSHOT_MISMATCH","FORM_SNAPSHOT_INVALID" -> error("FORM_SNAPSHOT_INVALID","表单快照无效");
            case "FORM_UNSUPPORTED" -> error(code,"暂时无法完整描述表单");
            case "STARTER_SELECTION_REQUIRED" -> error(code,"这个流程需要发起时手动选择审批人员，本期助手暂不支持");
            default -> Integer.valueOf(400).equals(failure.getCode())
                    ? error(tool.equals("prepare_review") || tool.equals("describe_start_form") || tool.equals("read_my_draft")
                        ? "INVALID_ARGUMENT" : "FIELD_INVALID","请检查字段、值类型和可写范围") : null;
        };
    }

    private static Map<String,Object> error(String code,String message) {
        return Map.of("error",Map.of("code",code,"message",message));
    }
}
