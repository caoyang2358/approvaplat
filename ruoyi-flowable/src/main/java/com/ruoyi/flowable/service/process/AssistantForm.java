package com.ruoyi.flowable.service.process;

import java.math.BigDecimal;
import java.util.*;
import com.ruoyi.common.exception.ServiceException;
import com.ruoyi.flowable.domain.vo.WorkflowProcessDraftView;
import com.ruoyi.flowable.domain.vo.WorkflowProcessFormView;
import com.ruoyi.flowable.service.WorkflowFormTemplateValidator.FieldType;
import com.ruoyi.flowable.service.attachment.WorkflowAttachmentService;
import com.ruoyi.flowable.service.process.WorkflowStartVariableValidator.FieldSpec;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** One deployed start form. Never serialize the underlying component tree to MCP. */
final class AssistantForm {
    private static final JsonMapper JSON = JsonMapper.shared();
    private final Map<String,FieldSpec> specs = new LinkedHashMap<>();
    private final List<Field> fields = new ArrayList<>();
    private final WorkflowStartVariableValidator validator;

    AssistantForm(WorkflowProcessFormView form, WorkflowStartVariableValidator validator) {
        if (!form.startMultiInstanceAssignments().isEmpty())
            throw new ServiceException("需要发起人选择审批人员", 400).setSubCode("STARTER_SELECTION_REQUIRED");
        this.validator = validator;
        var root = validator.parseTrustedSnapshot(form.content());
        validator.collectFieldSpecs(root, specs);
        collect(root.get("fields"), !root.path("disabled").asBoolean(false));
    }

    private void collect(JsonNode components, boolean enabled) {
        for (var component : components) {
            if (!visible(component)) continue;
            boolean editable = enabled && !component.path("disabled").asBoolean(false)
                    && !component.path("readonly").asBoolean(false);
            if (component.hasNonNull("vModel")) {
                var spec = specs.get(component.get("vModel").asString());
                fields.add(new Field(spec, component, editable && spec.writable() && spec.type()!=FieldType.OBJECT_LIST));
            }
            if (component.path("layout").asString("").equals("rowFormItem"))
                collect(component.path("children"), editable);
        }
    }

    private static boolean visible(JsonNode node) {
        return !node.path("workflowHidden").asBoolean(false) && node.path("workflowReadable").asBoolean(false);
    }

    WorkflowValidatedStartVariables validate(Map<String,Object> changes) {
        var allowed = new HashSet<String>();
        for (var field : fields)
            if (field.writable && field.spec.type()!=FieldType.UPLOAD_LIST) allowed.add(field.spec.name());
        if (!allowed.containsAll(changes.keySet()))
            throw new ServiceException("包含不可写字段",400).setSubCode("FIELD_INVALID");
        return validator.validateSubmission(specs, changes, Map.of(), false, true);
    }

    List<Map<String,Object>> describe() {
        return fields.stream().map(field -> field.describe(true, null)).toList();
    }

    Map<String,Object> detail(WorkflowProcessDraftView draft, WorkflowAttachmentService attachments) {
        var descriptions = new ArrayList<Map<String,Object>>();
        var values = new LinkedHashMap<String,Object>();
        var files = new ArrayList<Map<String,String>>();
        for (var field : fields) {
            String key = field.spec.name();
            if (!draft.variables().containsKey(key)) continue;
            Object saved = draft.variables().get(key);
            if (field.spec.type()==FieldType.UPLOAD_LIST) {
                if (saved == null || saved instanceof List<?> ids && ids.isEmpty()) continue;
                for (var item : (List<?>) saved) {
                    String id = (String)item;
                    String name = attachments.draftFileName(id,key,draft.draftId(),draft.processInstanceId());
                    files.add(Map.of("fileRef",id,"field",key,"name",name));
                }
            } else {
                values.put(key,field.safeValue(saved));
            }
            descriptions.add(field.describe(false,saved));
        }
        var view = new LinkedHashMap<String,Object>();
        view.put("draftId",draft.draftId());
        view.put("definitionId",draft.processDefinitionId());
        view.put("deploymentId",draft.deploymentId());
        view.put("processName",draft.processName());
        view.put("revision",draft.revisionNo());
        view.put("status",draft.status());
        view.put("editable",draft.editable());
        view.put("submittable",draft.submittable());
        view.put("statusReason",draft.statusReason());
        view.put("fields",descriptions);
        view.put("values",values);
        view.put("businessKey",draft.businessKey());
        view.put("attachments",files);
        view.put("instanceId",draft.processInstanceId());
        return view;
    }

    List<Map<String,String>> reviewFields(Map<String,Object> values, List<Map<String,Object>> display) {
        var missing = new ArrayList<Map<String,String>>();
        var remaining = new HashSet<>(values.keySet());
        for (var f : fields) {
            String key = f.spec.name(), label = f.node.path("label").asString("");
            var value = values.get(key);
            remaining.remove(key);
            boolean upload = f.spec.type()==FieldType.UPLOAD_LIST;
            if (label.isBlank()) label = key;
            boolean empty = validator.isEmptyValue(value);
            if (f.spec.required() && empty)
                missing.add(Map.of("code",upload ? "REQUIRED_ATTACHMENT" : "REQUIRED_FIELD",
                        "reason","请补充" + label,"field",key));
            if (upload && value!=null && !(value instanceof List<?> ids && ids.isEmpty())) throw incomplete();
            var shown = upload ? Map.of("text","无")
                    : empty ? Map.of("empty",true) : f.reviewValue(value);
            display.add(Map.of("key",key,"label",label,"displayValue",shown));
        }
        if (!remaining.isEmpty()) throw incomplete();
        return missing;
    }

    static ServiceException incomplete() {
        return new ServiceException("无法完整核实申请内容或附件，请在原平台检查",409)
                .setSubCode("REVIEW_CONTENT_UNAVAILABLE");
    }

    private static ServiceException unsupported() {
        return new ServiceException("表单无法完整投影",400).setSubCode("FORM_UNSUPPORTED");
    }

    private record Field(FieldSpec spec, JsonNode node, boolean writable) {
        // Only employee-facing facts belong in a Review. Keep tool hints and raw variables separate.
        private Map<String,?> reviewValue(Object value) {
            String tag = node.get("tag").asString();
            return switch (spec.type()) {
                case TEXT -> {
                    if (!(value instanceof String text)) throw incomplete();
                    if (tag.equals("tinymce") && (text.contains("<") || text.contains("&")))
                        throw unavailable("富文本排版无法完整展示");
                    yield Map.of("text",node.path("prepend").asString("") + text + node.path("append").asString(""));
                }
                case NUMBER -> {
                    if (!(value instanceof Number number)) throw incomplete();
                    var decimal = new BigDecimal(number.toString());
                    int scale = node.path("precision").asInt(-1);
                    if (scale > decimal.scale() && scale <= 20) decimal = decimal.setScale(scale);
                    yield Map.of("text",decimal.toPlainString());
                }
                case BOOLEAN -> {
                    if (!(value instanceof Boolean on)) throw incomplete();
                    if ((node.hasNonNull("active-value") && !node.get("active-value").equals(JSON.valueToTree(true)))
                            || (node.hasNonNull("inactive-value") && !node.get("inactive-value").equals(JSON.valueToTree(false))))
                        throw unavailable("开关取值与表单定义不一致");
                    String active = node.path("active-text").asString("");
                    String inactive = node.path("inactive-text").asString("");
                    if (active.isBlank()) active = "是";
                    if (inactive.isBlank()) inactive = "否";
                    if (active.equals(inactive)) throw unavailable("开关两种状态的名称相同");
                    yield Map.of("text",on ? active : inactive);
                }
                case NUMBER_RANGE, TEMPORAL_RANGE -> {
                    if (!(value instanceof List<?> pair) || pair.size()!=2
                            || !pair.stream().allMatch(v -> spec.type()==FieldType.NUMBER_RANGE
                                    ? v instanceof Number : v instanceof String s && !s.isBlank())) throw incomplete();
                    yield Map.of("text",pair.get(0)+" 至 "+pair.get(1));
                }
                case SCALAR -> Map.of("text",optionLabel(List.of(value)));
                case SCALAR_LIST, CASCADER -> {
                    if (!(value instanceof List<?> list)) throw incomplete();
                    if (spec.type()==FieldType.SCALAR_LIST)
                        yield Map.of("items",list.stream().map(v -> optionLabel(List.of(v))).toList());
                    if (list.get(0) instanceof List<?>)
                        yield Map.of("items",list.stream().map(v -> {
                            if (!(v instanceof List<?> path)) throw incomplete();
                            return optionLabel(path);
                        }).toList());
                    yield Map.of("text",optionLabel(list));
                }
                // V1 does not accept el-table-column as a bound start variable. Never infer keys by position.
                case OBJECT_LIST -> throw unavailable("无法核实明细表的列与行数据对应关系");
                case UPLOAD_LIST -> throw incomplete();
            };
        }

        private String optionLabel(List<?> path) {
            var level = node.path("options");
            var labels = new StringJoiner(" / ");
            for (Object code : path) {
                JsonNode match = null;
                if (!level.isArray() || level.size()>500) throw unavailable("无法读取完整选项");
                for (var item : level) {
                    var configured = optionValue(item);
                    // JSON numbers can arrive as different Java Number types. Never coerce "1" to 1.
                    boolean same = configured instanceof Number a && code instanceof Number b
                            ? new BigDecimal(a.toString()).compareTo(new BigDecimal(b.toString()))==0
                            : configured.equals(code);
                    if (!same) continue;
                    if (match!=null) throw unavailable("选项编码重复");
                    match = item;
                }
                String label = match==null ? "" : match.path("label").asString("");
                if (label.isBlank()) throw unavailable("无法匹配选项名称");
                for (var item : level)
                    if (item!=match && label.equals(item.path("label").asString(""))) throw unavailable("选项名称重复");
                labels.add(label);
                level = match.path("children");
            }
            if (path.isEmpty() || (spec.type()==FieldType.CASCADER && !level.isEmpty()))
                throw unavailable("级联路径不完整");
            return labels.toString();
        }

        private ServiceException unavailable(String reason) {
            String label = node.path("label").asString("");
            return new ServiceException((label.isBlank() ? "此字段" : label) + "：" + reason + "，请在原平台核对",409)
                    .setSubCode("REVIEW_CONTENT_UNAVAILABLE");
        }

        private Object optionValue(JsonNode item) {
            var v = item.path("value");
            if (!(v.isString() || v.isNumber() || v.isBoolean())) throw unsupported();
            return JSON.convertValue(v,Object.class);
        }

        Map<String,Object> describe(boolean full, Object saved) {
            var result = new LinkedHashMap<String,Object>();
            result.put("key",spec.name());
            result.put("label",node.path("label").asString(""));
            result.put("valueType",spec.type().name());
            if (full) {
                result.put("writable",writable);
                result.put("required",writable && spec.required());
                result.put("constraints",constraints());
            }
            var hints = hints(full,saved);
            if (!hints.isEmpty()) result.put("hints",hints);
            return result;
        }

        private Map<String,Object> constraints() {
            var out = new LinkedHashMap<String,Object>();
            switch (spec.type()) {
                case TEXT -> {
                    out.put("minLength",spec.minLength());
                    out.put("maxLength",spec.maxLength());
                }
                case SCALAR, NUMBER, BOOLEAN -> { }
                default -> {
                    out.put("minItems",spec.minItems());
                    out.put("maxItems",spec.maxItems());
                }
            }
            if (spec.type()==FieldType.NUMBER || spec.type()==FieldType.NUMBER_RANGE)
                out.put("numericType",spec.numericType().name());
            if (spec.minimum()!=null) out.put("minimum",spec.minimum());
            if (spec.maximum()!=null) out.put("maximum",spec.maximum());
            if (!spec.enumValues().isEmpty()) out.put("enumValues",spec.enumValues().stream().sorted().toList());
            return out;
        }

        private List<Map<String,String>> columns() {
            var columns = new ArrayList<Map<String,String>>();
            for (var c : node.path("children")) {
                if (!visible(c) || !"el-table-column".equals(c.path("tag").asString(""))) continue;
                String label = c.path("label").asString("");
                String key = c.path("vModel").asString("");
                columns.add(key.isBlank() ? Map.of("label",label) : Map.of("label",label,"key",key));
            }
            return columns;
        }

        private Object safeValue(Object value) {
            if (value==null || spec.type()!=FieldType.OBJECT_LIST) return value;
            if (!(value instanceof List<?> items)) throw unsupported();
            var columns = columns();
            var rows = new ArrayList<Map<String,Object>>();
            for (Object row : items) {
                if (!(row instanceof Map<?,?> properties)) throw unsupported();
                var filtered = new LinkedHashMap<String,Object>();
                for (var column : columns) {
                    String key = column.get("key");
                    if (key!=null && properties.containsKey(key))
                        filtered.put(key,properties.get(key));
                }
                rows.add(filtered);
            }
            return rows;
        }

        private Map<String,Object> hints(boolean full, Object saved) {
            var out = new LinkedHashMap<String,Object>();
            String tag = node.get("tag").asString();
            if (tag.equals("el-table")) {
                out.put("columns",columns());
                if (full) out.put("displayOnly",true);
            }
            if (tag.equals("tinymce")) out.put("textFormat","richText");
            if (tag.equals("el-color-picker")) out.put("textFormat","color");
            if (tag.equals("el-date-picker") || tag.equals("el-time-picker")) {
                out.put("pickerType",tag.equals("el-time-picker") ? "time" : node.path("type").asString("date"));
                copy(out,"value-format","valueFormat");
            }
            if (tag.equals("el-color-picker")) copy(out,"color-format","valueFormat");
            if (node.path("options").isArray()) {
                var choices = options(node.get("options"),full,saved);
                if (!choices.isEmpty()) out.put("options",choices);
            }
            if (!full) return out;
            if (node.path("step").asDouble(0)>0) copy(out,"step","step");
            if (node.path("precision").isIntegralNumber() && node.get("precision").asInt()>=0) copy(out,"precision","precision");
            if (tag.equals("el-rate") && node.path("allow-half").asBoolean(false)) out.put("step",0.5);
            if (tag.equals("el-upload")) {
                copy(out,"accept","uploadAccept");
                if (node.path("limit").asInt(0)>0) copy(out,"limit","uploadLimit");
                if (node.path("fileSize").asDouble(0)>0) {
                    double size = node.get("fileSize").asDouble();
                    out.put("uploadMaxSizeMB","KB".equalsIgnoreCase(node.path("sizeUnit").asString("")) ? size/1024 : size);
                }
            } else if (node.hasNonNull("defaultValue")) {
                out.put("defaultValue",safeValue(JSON.convertValue(node.get("defaultValue"),Object.class)));
            }
            return out;
        }

        private void copy(Map<String,Object> out,String key,String target) {
            if (node.hasNonNull(key) && !node.get(key).asString("").isBlank())
                out.put(target,JSON.convertValue(node.get(key),Object.class));
        }

        private List<Map<String,Object>> options(JsonNode nodes, boolean full, Object saved) {
            var result = new ArrayList<Map<String,Object>>();
            if (nodes.size()>500) throw unsupported();
            for (var item : nodes) {
                Object code = optionValue(item);
                Object next = saved;
                if (!full) {
                    if (spec.type()==FieldType.CASCADER && saved instanceof List<?> path) {
                        if (path.isEmpty() || !code.equals(path.get(0))) continue;
                        next = path.subList(1,path.size());
                    } else if (!(saved instanceof List<?> group ? group.contains(code) : code.equals(saved))) continue;
                }
                var choice = new LinkedHashMap<String,Object>();
                choice.put("label",item.path("label").asString(""));
                choice.put("value",code);
                if (item.hasNonNull("children")) {
                    var children = options(item.get("children"),full,next);
                    if (!children.isEmpty()) choice.put("children",children);
                }
                result.add(choice);
            }
            return result;
        }
    }
}
