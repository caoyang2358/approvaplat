package com.ruoyi.web.assistant;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import org.junit.jupiter.api.Test;
import org.mockito.MockedStatic;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import com.ruoyi.common.utils.uuid.IdUtils;
import com.ruoyi.framework.web.service.SysPermissionService;
import com.ruoyi.framework.web.service.TokenService;

class AssistantAccessTest {
    private static final String INSERT =
            "INSERT INTO wf_assistant_session(session_id,owner_id) VALUES(?,?)";

    @Test
    void sessionIdCollisionRetriesWithoutReplacingTheExistingSession() {
        JdbcTemplate database = mock(JdbcTemplate.class);
        when(database.update(eq(INSERT), eq("5bd3d84e-9d9f-4dd9-8981-ff096da7a391"), eq(106L)))
                .thenThrow(new DuplicateKeyException("existing session"));
        when(database.update(eq(INSERT), eq("766d27dc-6ac8-45c8-b1c8-084b4058b064"), eq(106L)))
                .thenReturn(1);
        AssistantAccess access = new AssistantAccess(database, mock(TokenService.class),
                mock(SysPermissionService.class), "a".repeat(48), "b".repeat(48), false);

        try (MockedStatic<IdUtils> identifiers = mockStatic(IdUtils.class)) {
            identifiers.when(IdUtils::randomUUID)
                    .thenReturn("5bd3d84e-9d9f-4dd9-8981-ff096da7a391",
                            "766d27dc-6ac8-45c8-b1c8-084b4058b064");

            String created = access.createSession(106L);

            assertThat(created).isEqualTo("766d27dc-6ac8-45c8-b1c8-084b4058b064");
            verify(database, times(1)).update(INSERT,
                    "5bd3d84e-9d9f-4dd9-8981-ff096da7a391", 106L);
            verify(database, times(1)).update(INSERT,
                    "766d27dc-6ac8-45c8-b1c8-084b4058b064", 106L);
        }
    }
}
