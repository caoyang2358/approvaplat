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

record ToolContract(McpSchema.Tool tool, Map<String,Object> advertised, int version,
        String digest, String revision) {
    static final String VERSION="com.approvaplat/contractVersion", DIGEST="com.approvaplat/schemaDigest",
            REVISION="com.approvaplat/catalogRevision";

    static ToolContract load(ObjectMapper json) throws Exception {
        var resource = new ClassPathResource("assistant/tool-contracts.json");
        var catalog=json.readTree(resource.getContentAsByteArray());
        var registered=new ArrayList<McpSchema.Tool>();
        JsonNode signedEntry=null;
        for (var entry: catalog.get("tools")) {
            if (AssistantAccess.TOOL.equals(entry.get("name").asString())) {
                registered.add(McpJsonDefaults.getMapper().readValue(entry.toString(),McpSchema.Tool.class));
                signedEntry=entry;
            }
        }
        if (registered.size()!=1 || signedEntry==null) throw new IllegalStateException("Missing or duplicate assistant tool");
        var source=registered.get(0);
        int version=catalog.get("contractVersion").asInt();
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
                sha256(version+"|"+tool.name()+"|"+digest));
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
