package com.ruoyi.web.assistant;

import java.nio.file.Files;
import java.nio.file.Path;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
@ConditionalOnProperty(name = "assistant.enabled", havingValue = "true")
public class AssistantPrivateHttps {
    @Bean
    ApplicationRunner requirePrivateHttps(
            @Value("${server.address:}") String address,
            @Value("${server.ssl.enabled:false}") boolean tlsEnabled,
            @Value("${server.ssl.key-store:}") String keyStore) {
        return new ApplicationRunner() {
            @Override
            public void run(ApplicationArguments arguments) throws Exception {
                if (!tlsEnabled || !"127.0.0.1".equals(address)
                        || !Files.isReadable(Path.of(keyStore))) {
                    throw new IllegalStateException(
                            "Assistant requires HTTPS on an explicitly bound address and a readable server key store");
                }
            }
        };
    }
}
