package com.ruoyi.web.assistant;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import org.erdtman.jcs.JsonCanonicalizer;
import org.springframework.core.io.ClassPathResource;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.JsonNode;
import io.modelcontextprotocol.spec.McpSchema;
import io.modelcontextprotocol.json.McpJsonDefaults;
import io.modelcontextprotocol.json.schema.JsonSchemaValidator;
import io.modelcontextprotocol.json.schema.JsonSchemaValidator.ValidationResponse;
import com.networknt.schema.SchemaRegistry;
import com.networknt.schema.dialect.Dialects;

record ToolContract(McpSchema.Tool tool, Map<String,Object> advertised, int version,
        String digest, String revision) {
    static final String VERSION="com.approvaplat/contractVersion", DIGEST="com.approvaplat/schemaDigest",
            REVISION="com.approvaplat/catalogRevision";

    static final Set<String> PUBLISHED = Set.of(AssistantAccess.TOOL, "describe_start_form", "list_my_drafts",
            "read_my_draft", "create_draft", "patch_draft", "prepare_review", "submit_reviewed", "get_submission_result");

    static List<ToolContract> load(ObjectMapper json) throws Exception {
        var resource = new ClassPathResource("assistant/tool-contracts.json");
        var catalog=json.readTree(resource.getContentAsByteArray());
        var entries = new TreeMap<String,JsonNode>();
        int version = catalog.get("contractVersion").asInt();
        for (var entry : catalog.get("tools")) {
            String name = entry.get("name").asString();
            if (PUBLISHED.contains(name) && entries.put(name,entry)!=null)
                throw new IllegalStateException("Duplicate assistant tool "+name);
        }
        if (!entries.keySet().equals(PUBLISHED)) throw new IllegalStateException("Incomplete assistant contracts");
        String revision = sha256(version+"|"+entries);
        var tools = new ArrayList<ToolContract>();
        for (var entry : entries.values()) tools.add(parse(json,entry,version,revision));
        return tools;
    }

    // The SDK default only enables 2020-12. The signed form output explicitly uses draft 7.
    static JsonSchemaValidator outputValidator(ObjectMapper json) {
        var draft7 = SchemaRegistry.withDialect(Dialects.getDraft7());
        return (schema, result) -> {
            if (!"http://json-schema.org/draft-07/schema#".equals(schema.get("$schema")))
                return McpJsonDefaults.getSchemaValidator().validate(schema, result);
            var errors = draft7.getSchema(json.valueToTree(schema)).validate(json.valueToTree(result));
            return errors.isEmpty() ? ValidationResponse.asValid(json.writeValueAsString(result))
                    : ValidationResponse.asInvalid("Invalid form projection");
        };
    }

    boolean valid(Map<String,Object> args) {
        return args!=null && McpJsonDefaults.getSchemaValidator().validate(input(),args).valid();
    }

    @SuppressWarnings("unchecked")
    private Map<String,Object> input() {
        return (Map<String,Object>)advertised.get("inputSchema");
    }

    private static ToolContract parse(ObjectMapper json, JsonNode signedEntry,int version,String revision) throws Exception {
        var source=McpJsonDefaults.getMapper().readValue(signedEntry.toString(),McpSchema.Tool.class);
        Map<?,?> input=json.convertValue(signedEntry.get("inputSchema"),Map.class);
        Map<?,?> output=json.convertValue(signedEntry.get("outputSchema"),Map.class);
        String digest=fingerprint(json,input)+"."+fingerprint(json,output);
        var tool=McpSchema.Tool.builder().name(source.name()).title(source.title())
                .description(source.description()).inputSchema(source.inputSchema())
                .outputSchema(source.outputSchema()).annotations(source.annotations())
                .meta(Map.of(VERSION,version,DIGEST,digest)).build();
        var advertised=new LinkedHashMap<String,Object>();
        advertised.put("name",source.name());
        if (source.title()!=null) advertised.put("title",source.title());
        advertised.put("description",source.description());
        advertised.put("inputSchema",input);
        advertised.put("outputSchema",output);
        advertised.put("_meta",tool.meta());
        return new ToolContract(tool,Map.copyOf(advertised),version,digest,
                revision);
    }

    private static String fingerprint(ObjectMapper json,Map<?,?> schema) throws Exception {
        Object dialect=schema.get("$schema");
        var payload=List.of(dialect==null ? "https://json-schema.org/draft/2020-12/schema" : dialect, normalize(schema));
        return sha256(new JsonCanonicalizer(json.writeValueAsString(payload)).getEncodedString());
    }
    private static Object normalize(Object node) {
        if (!(node instanceof Map<?,?> schema)) return node;
        var out=new TreeMap<String,Object>();
        schema.forEach((key,value) -> {
            String k=(String)key;
            switch(k) {
                case "title","description","examples" -> { }
                case "properties","patternProperties","definitions","$defs","dependentSchemas" -> {
                    var children=new TreeMap<String,Object>();
                    ((Map<?,?>)value).forEach((name,v)->children.put((String)name,normalize(v)));
                    out.put(k,children);
                }
                case "required" -> out.put(k,((List<?>)value).stream().map(String.class::cast).sorted().toList());
                case "allOf","anyOf","oneOf","prefixItems" -> out.put(k,((List<?>)value).stream().map(ToolContract::normalize).toList());
                case "items","contains","if","then","else","not","propertyNames","additionalProperties",
                        "additionalItems","unevaluatedItems","unevaluatedProperties" -> out.put(k,normalize(value));
                default -> out.put(k,value);
            }
        });
        return out;
    }
    private static String sha256(String input) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(input.getBytes(StandardCharsets.UTF_8)));
    }
}
