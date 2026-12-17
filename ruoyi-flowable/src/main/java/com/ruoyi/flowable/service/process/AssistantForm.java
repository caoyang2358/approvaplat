package com.ruoyi.flowable.service.process;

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
            boolean supplied = remaining.remove(key);
            boolean upload = f.spec.type()==FieldType.UPLOAD_LIST;
            if (label.isBlank()) label = key;
            if (f.spec.required() && validator.isEmptyValue(value))
                missing.add(Map.of("code",upload ? "REQUIRED_ATTACHMENT" : "REQUIRED_FIELD",
                        "reason","请补充" + label,"field",key));
            if (upload) {
                if (value!=null && !(value instanceof List<?> ids && ids.isEmpty())) throw incomplete();
                continue;
            }
            if (!Objects.equals(value, f.safeValue(value))) throw incomplete();
            var hints = f.hints(false,value);
            if (value!=null && f.node.path("options").isArray() && !validator.isEmptyValue(value)
                    && !hints.containsKey("options")) throw unsupported();
            var item = new LinkedHashMap<String,Object>();
            item.put("key",key);
            item.put("label",label);
            Object shown = value instanceof Number ? value.toString() : value;
            if (!supplied) shown = "（未填写）";
            else if (!hints.isEmpty() && value!=null)
                shown = JSON.writeValueAsString(Map.of("值",value,"说明",hints));
            item.put("displayValue",shown);
            display.add(item);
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
                var v = item.path("value");
                if (!(v.isString() || v.isNumber() || v.isBoolean())) throw unsupported();
                Object code = JSON.convertValue(v,Object.class);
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
