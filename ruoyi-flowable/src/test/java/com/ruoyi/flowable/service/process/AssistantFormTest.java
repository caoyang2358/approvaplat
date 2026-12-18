package com.ruoyi.flowable.service.process;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import com.ruoyi.flowable.domain.vo.WorkflowProcessFormView;
import com.ruoyi.flowable.service.WorkflowFormTemplateValidator;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class AssistantFormTest {
    private final WorkflowStartVariableValidator validator =
            new WorkflowStartVariableValidator(new WorkflowFormTemplateValidator());

    private AssistantForm form(String fields) {
        String content = "{\"fields\":[" + fields.replace("\"tag\":",
                "\"layout\":\"colFormItem\",\"workflowHidden\":false,\"workflowReadable\":true,\"workflowWritable\":true,\"tag\":") + "]}";
        return new AssistantForm(new WorkflowProcessFormView("a", "b", null, "TEMPLATE", 1L, "form",
                "start", "申请", "开始", content, Instant.EPOCH, List.of()), validator);
    }

    @Test
    void frozenPermissionsDefaultsAndActualValuesAreSeparate() {
        var form = form("""
                {"layout":"rowFormItem","workflowReadable":false,"workflowHidden":true,"workflowWritable":false,
                 "children":[{"tag":"el-input","vModel":"secret","defaultValue":"hidden"}]},
                {"layout":"rowFormItem","workflowReadable":true,"workflowHidden":false,"workflowWritable":false,
                 "children":[{"tag":"el-input","vModel":"readonlyText","required":true}]},
                {"tag":"el-switch","vModel":"flag","defaultValue":true},
                {"tag":"el-input-number","vModel":"amount","min":0,"step":0.5,"precision":1,"defaultValue":99},
                {"tag":"el-input","vModel":"disabledText","disabled":true,"required":true}
                """);
        var fields = form.describe();
        assertThat(fields).extracting(f -> f.get("key")).containsExactly("readonlyText", "flag", "amount", "disabledText");
        assertThat(fields.get(0)).containsEntry("required", false).containsEntry("writable", false);
        assertThat(fields.get(3)).containsEntry("writable", false);
        assertThat(fields.get(2).get("hints")).isEqualTo(Map.of("step", 0.5, "precision", 1, "defaultValue", 99));
        var changes = Map.<String,Object>of("flag", false, "amount", 0);
        assertThat(form.validate(changes).variables()).isEqualTo(changes);
        assertThat(form.validate(Map.of()).variables()).isEmpty();
        for (String key : List.of("secret", "readonlyText", "disabledText", "missing"))
            assertThatThrownBy(() -> form.validate(Map.of(key, "value"))).hasMessageContaining("不可写");
        assertThatThrownBy(() -> form.validate(Map.of("amount", -1))).isInstanceOf(com.ruoyi.common.exception.ServiceException.class);
    }

    @Test
    void reviewListsAllRequirementsAndNeverSilentlyDropsSavedContent() {
        var form = form("""
                {"tag":"el-input","vModel":"reason","required":true},
                {"tag":"el-upload","vModel":"receipt","required":true},
                {"tag":"el-switch","vModel":"urgent"},
                {"tag":"el-input-number","vModel":"amount"}
                """);
        var display = new java.util.ArrayList<Map<String,Object>>();
        var issues = form.reviewFields(Map.of("urgent",false,"amount",0), display);
        assertThat(issues).extracting(i -> i.get("code")).containsExactly("REQUIRED_FIELD","REQUIRED_ATTACHMENT");
        assertThat(display).extracting(i -> i.get("displayValue")).containsExactly(
                Map.of("empty",true),Map.of("text","无"),Map.of("text","否"),Map.of("text","0"));
        for (var key : List.of("receipt","hidden"))
            assertThatThrownBy(() -> form.reviewFields(Map.of(key,List.of("id")),new java.util.ArrayList<>()))
                    .hasMessageContaining("无法完整核实");
        var optional = form("""
                {"tag":"el-upload","vModel":"file"},
                {"tag":"el-date-picker","vModel":"days","type":"daterange","value-format":"YYYY-MM-DD"}
                """);
        display.clear();
        assertThat(optional.reviewFields(Map.of("file",List.of(),"days",List.of("2026-09-01","2026-09-30")), display)).isEmpty();
        assertThat(display.get(1)).containsEntry("displayValue", Map.of("text","2026-09-01 至 2026-09-30"));
    }

    @Test
    void reviewUsesFrozenLabelsAndPreservesOrderPrecisionAndExplicitFalse() {
        var form = form("""
                {"tag":"el-input-number","vModel":"amount","label":"金额（元）","precision":2},
                {"tag":"el-switch","vModel":"express","inactive-text":"普通","active-value":true,"inactive-value":false},
                {"tag":"el-radio-group","vModel":"single","options":[{"label":"文字","value":"1"},{"label":"数字","value":1}]},
                {"tag":"el-checkbox-group","vModel":"multi","options":[{"label":"一","value":1},{"label":"零","value":0}]},
                {"tag":"el-cascader","vModel":"place","options":[{"value":"A","label":"省","children":[{"value":0,"label":"市"}]}]},
                {"tag":"el-time-picker","vModel":"clock","is-range":true},
                {"tag":"el-slider","vModel":"range","range":true},
                {"tag":"el-input","vModel":"memo","type":"textarea"}
                """);
        var values = Map.<String,Object>of("amount",1.2,"express",false,"single","1","multi",List.of(0L,1),
                "place",List.of(List.of("A",0)), "clock",List.of("10:00","11:00"),"range",List.of(0,10),"memo","第一行\\n第二行");
        var display = new java.util.ArrayList<Map<String,Object>>();
        form.reviewFields(form.validate(values).variables(),display);
        assertThat(display).extracting(i -> i.get("displayValue")).containsExactly(
                Map.of("text","1.20"),Map.of("text","普通"),Map.of("text","文字"),Map.of("items",List.of("零","一")),
                Map.of("items",List.of("省 / 市")),Map.of("text","10:00 至 11:00"),Map.of("text","0 至 10"),
                Map.of("text","第一行\\n第二行"));
        assertThat(display.get(0)).containsEntry("label","金额（元）");
    }

    @Test
    void reviewBlocksUnverifiableContentInsteadOfShowingRawData() {
        var form = form("""
                {"tag":"el-select","vModel":"choice","multiple":true,"options":[{"value":"A","label":"甲"}]},
                {"tag":"el-select","vModel":"dup","options":[{"value":1,"label":"甲"},{"value":1,"label":"乙"}]},
                {"tag":"tinymce","vModel":"rich"},
                {"tag":"el-switch","vModel":"toggle","active-text":"相同","inactive-text":"相同"},
                {"tag":"el-cascader","vModel":"area","options":[{"value":1,"label":"省","children":[{"value":2,"label":"市"}]}]},
                {"tag":"el-table","vModel":"rows","children":[{"tag":"el-table-column","label":"姓名"}]}
                """);
        Map.<String,Object>of("choice",List.of("A","B"),"dup",1,"toggle",false,"area",List.of(1),
                "rich","<p>内容</p>","rows",List.of(Map.of("name","A")))
                .forEach((key,value) -> assertThatThrownBy(() ->
                        form.reviewFields(Map.of(key,value),new java.util.ArrayList<>())).hasMessageContaining("请在原平台核对"));
        assertThatThrownBy(() -> form("""
                {"tag":"el-table","vModel":"rows","children":[{"tag":"el-table-column","vModel":"person","label":"姓名"}]}
                """)).isInstanceOf(com.ruoyi.common.exception.ServiceException.class);
    }

    @Test
    void complexComponentShapesUseDeployedKeysAndOnlySafeHints() {
        var form = form("""
                {"tag":"el-select","vModel":"choice","options":[{"label":"a","value":"1"},{"label":"b","value":1}]},
                {"tag":"el-cascader","vModel":"place","options":[{"value":"A","children":[{"value":0,"label":"B"}]}]},
                {"tag":"el-radio-group","vModel":"single"},
                {"tag":"el-checkbox-group","vModel":"multi"},
                {"tag":"el-date-picker","vModel":"days","type":"daterange","value-format":"YYYY-MM-DD"},
                {"tag":"el-time-picker","vModel":"clock","value-format":"HH:mm"},
                {"tag":"el-slider","vModel":"range","range":true,"min":0,"max":10},
                {"tag":"el-rate","vModel":"score","allow-half":true},
                {"tag":"el-color-picker","vModel":"color","color-format":"rgb"},
                {"tag":"tinymce","vModel":"rich"},
                {"tag":"el-table","vModel":"rows","children":[{"tag":"el-table-column","label":"姓名"}],
                 "defaultValue":[{"private":"不可见"}]},
                {"tag":"el-upload","vModel":"files","accept":".pdf","limit":2,"defaultValue":["不可见"]},
                {"tag":"el-button","label":"按钮"}
                """);
        var fields = form.describe();
        assertThat(fields).extracting(f -> f.get("valueType")).containsExactly("SCALAR", "CASCADER", "SCALAR",
                "SCALAR_LIST", "TEMPORAL_RANGE", "TEXT", "NUMBER_RANGE", "NUMBER", "TEXT", "TEXT",
                "OBJECT_LIST", "UPLOAD_LIST");
        assertThat(fields.get(5).get("hints")).isEqualTo(Map.of("pickerType", "time", "valueFormat", "HH:mm"));
        assertThat(fields.get(7).get("hints")).isEqualTo(Map.of("step", 0.5));
        assertThat(fields.get(10)).containsEntry("writable", false);
        assertThat(fields.toString()).doesNotContain("不可见");
        for (String key : List.of("rows", "files"))
            assertThatThrownBy(() -> form.validate(Map.of(key, List.of()))).hasMessageContaining("不可写");
    }
}
