import java.io.StringReader;
import javax.xml.transform.stream.StreamSource;
import javax.xml.validation.Schema;
import org.flowable.bpmn.converter.BpmnXMLConverter;
import org.xml.sax.SAXException;

/** Checks the actual extracted dependency layout, including relative XSD imports. */
public class VerifyBpmnSchema extends BpmnXMLConverter {
    public static void main(String[] args) throws Exception {
        Schema schema = new VerifyBpmnSchema().createSchema();
        String valid = "<definitions xmlns=\"http://www.omg.org/spec/BPMN/20100524/MODEL\" "
                + "targetNamespace=\"urn:approvaplat:package-check\">"
                + "<process id=\"package_check\" isExecutable=\"true\">"
                + "<startEvent id=\"start\"/><userTask id=\"review\"/><endEvent id=\"end\"/>"
                + "<sequenceFlow id=\"to_review\" sourceRef=\"start\" targetRef=\"review\"/>"
                + "<sequenceFlow id=\"to_end\" sourceRef=\"review\" targetRef=\"end\"/>"
                + "</process></definitions>";
        schema.newValidator().validate(new StreamSource(new StringReader(valid)));
        try {
            schema.newValidator().validate(new StreamSource(new StringReader(
                    valid.replace("isExecutable=\"true\"", "isExecutable=\"invalid\""))));
            throw new AssertionError("Invalid BPMN unexpectedly passed XSD validation");
        } catch (SAXException expected) {
            System.out.println("BPMN schema check passed: valid model accepted, invalid model rejected.");
        }
    }
}
