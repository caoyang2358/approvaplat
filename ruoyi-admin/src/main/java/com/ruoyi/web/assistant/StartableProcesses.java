package com.ruoyi.web.assistant;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import org.flowable.engine.RepositoryService;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import com.ruoyi.common.exception.ServiceException;
import com.ruoyi.flowable.domain.dto.WorkflowStartableProcessQueryDto;
import com.ruoyi.flowable.service.process.WorkflowProcessDefinitionQueryService;
import com.ruoyi.flowable.service.task.WorkflowStartMultiInstanceContract;

@Service
public class StartableProcesses {
    private final WorkflowProcessDefinitionQueryService definitions;
    private final RepositoryService repository;
    StartableProcesses(WorkflowProcessDefinitionQueryService definitions, RepositoryService repository) {
        this.definitions = definitions;
        this.repository = repository;
    }

    @Transactional(readOnly=true, isolation=Isolation.REPEATABLE_READ)
    public Map<String,Object> query(Map<String,Object> args) {
        if (args == null || !Set.of("processName","processKey","category").containsAll(args.keySet())
                || args.values().stream().anyMatch(v -> !(v instanceof String s) || s.isBlank() || s.codePointCount(0,s.length())>255)) {
            return error("INVALID_FILTER","请检查流程筛选字段和长度");
        }
        var filter = new WorkflowStartableProcessQueryDto((String)args.get("processKey"),
                (String)args.get("processName"), (String)args.get("category"));
        var rows = definitions.listStartableForExport(filter);
        var items = new ArrayList<Map<String,Object>>();
        for (var row : rows) {
            if (row.definitionId()==null || row.deploymentId()==null || row.processKey()==null || row.version()<1) {
                throw new ServiceException("流程部署信息不完整").setSubCode("RESULT_INCOMPLETE");
            }
            var selections = WorkflowStartMultiInstanceContract.describe(repository.getBpmnModel(row.definitionId()), row.processKey());
            if (!selections.isEmpty()) continue;
            var item = new LinkedHashMap<String,Object>();
            item.put("definitionId",row.definitionId());
            item.put("deploymentId",row.deploymentId());
            item.put("processKey",row.processKey());
            item.put("processName",row.processName()==null || row.processName().isBlank() ? null : row.processName());
            item.put("category",row.category());
            item.put("version",row.version());
            items.add(item);
        }
        if (!rows.isEmpty() && items.isEmpty()) return error("STARTER_SELECTION_REQUIRED","匹配的流程需要发起人选人");
        return Map.of("items", items, "total",items.size());
    }
    static Map<String,Object> error(String code, String message) {
        return Map.of("error",Map.of("code",code,"message",message));
    }
}
