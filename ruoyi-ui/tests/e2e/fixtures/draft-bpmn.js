export function bpmn(key) {
  return `<?xml version="1.0" encoding="UTF-8"?>
<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:flowable="http://flowable.org/bpmn"
 xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"
 xmlns:di="http://www.omg.org/spec/DD/20100524/DI" targetNamespace="urn:draft:e2e">
 <process id="${key}" name="草稿整链回归" isExecutable="true">
  <extensionElements><flowable:properties>
   <flowable:property name="approva.startScope.ruleVersion" value="1"/><flowable:property name="approva.startScope.type" value="PUBLIC"/>
   <flowable:property name="approva.startScope.targetIds" value=""/><flowable:property name="approva.startScope.noMatchPolicy" value="FAIL"/>
  </flowable:properties></extensionElements>
  <startEvent id="start" name="申请"><extensionElements><flowable:formProperty id="requestTitle" name="申请标题" type="string" required="true" readable="true" writable="true"/></extensionElements></startEvent>
  <sequenceFlow id="toReview" sourceRef="start" targetRef="review"/>
  <userTask id="review" name="审批"><extensionElements><flowable:properties>
   <flowable:property name="approva.assignment.ruleVersion" value="1"/><flowable:property name="approva.assignment.type" value="STARTER"/>
   <flowable:property name="approva.assignment.targetIds" value=""/><flowable:property name="approva.assignment.formField" value=""/>
   <flowable:property name="approva.assignment.noMatchPolicy" value="FAIL"/>
  </flowable:properties></extensionElements></userTask>
  <sequenceFlow id="toEnd" sourceRef="review" targetRef="end"/><endEvent id="end"/>
 </process>
 <bpmndi:BPMNDiagram id="diagram"><bpmndi:BPMNPlane id="plane" bpmnElement="${key}">
  <bpmndi:BPMNShape id="start_di" bpmnElement="start"><dc:Bounds x="100" y="100" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="review_di" bpmnElement="review"><dc:Bounds x="230" y="80" width="100" height="80"/></bpmndi:BPMNShape>
  <bpmndi:BPMNShape id="end_di" bpmnElement="end"><dc:Bounds x="430" y="100" width="36" height="36"/></bpmndi:BPMNShape>
  <bpmndi:BPMNEdge id="toReview_di" bpmnElement="toReview"><di:waypoint x="136" y="118"/><di:waypoint x="230" y="118"/></bpmndi:BPMNEdge>
  <bpmndi:BPMNEdge id="toEnd_di" bpmnElement="toEnd"><di:waypoint x="330" y="118"/><di:waypoint x="430" y="118"/></bpmndi:BPMNEdge>
 </bpmndi:BPMNPlane></bpmndi:BPMNDiagram>
</definitions>`
}
