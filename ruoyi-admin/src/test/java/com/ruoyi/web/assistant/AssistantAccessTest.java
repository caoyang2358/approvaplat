package com.ruoyi.web.assistant;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.ArgumentMatchers.isNull;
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
import com.ruoyi.common.core.domain.model.LoginUser;
import com.ruoyi.framework.web.service.SysPermissionService;
import com.ruoyi.framework.web.service.TokenService;

class AssistantAccessTest {
    private static final String INSERT =
            "INSERT INTO wf_assistant_session(session_id,owner_id,first_input_id) VALUES(?,?,?)";

    @Test
    void detailNeedsBothPermissionsEvenForDraftWithoutFiles() {
        var user = new LoginUser();
        for (int bits = 0; bits < 8; bits++) {
            var rights = new java.util.HashSet<String>();
            if ((bits & 1) != 0) rights.add("workflow:process:draftQuery");
            if ((bits & 2) != 0) rights.add("workflow:attachment:query");
            if ((bits & 4) != 0) rights.add("workflow:process:draftSubmit");
            user.setPermissions(rights);
            var text = AssistantAccess.scope(user, "employee_text");
            var button = AssistantAccess.scope(user, "review_confirm");
            assertThat(text).doesNotContain("submit_reviewed");
            assertThat(button.contains("get_submission_result")).isEqualTo((bits & 3) == 3);
            assertThat(text.contains("prepare_review")).isEqualTo(bits == 7);
            assertThat(button.contains("submit_reviewed")).isEqualTo(bits == 7);
            assertThat(AssistantAccess.scope(user, "employee_text").contains("read_my_draft")).isEqualTo((bits & 3) == 3);
        }
    }

    @Test
    void sessionIdCollisionRetriesWithoutReplacingTheExistingSession() {
        JdbcTemplate database = mock(JdbcTemplate.class);
        when(database.update(eq(INSERT), eq("5bd3d84e-9d9f-4dd9-8981-ff096da7a391"), eq(106L), isNull()))
                .thenThrow(new DuplicateKeyException("existing session"));
        when(database.update(eq(INSERT), eq("766d27dc-6ac8-45c8-b1c8-084b4058b064"), eq(106L), isNull()))
                .thenReturn(1);
        AssistantAccess access = new AssistantAccess(database, mock(TokenService.class),
                mock(SysPermissionService.class), "a".repeat(48), "b".repeat(48), false,
                false, java.util.List.of());

        try (MockedStatic<IdUtils> identifiers = mockStatic(IdUtils.class)) {
            identifiers.when(IdUtils::randomUUID)
                    .thenReturn("5bd3d84e-9d9f-4dd9-8981-ff096da7a391",
                            "766d27dc-6ac8-45c8-b1c8-084b4058b064");

            String created = access.createSession(106L);

            assertThat(created).isEqualTo("766d27dc-6ac8-45c8-b1c8-084b4058b064");
            verify(database, times(1)).update(INSERT,
                    "5bd3d84e-9d9f-4dd9-8981-ff096da7a391", 106L, null);
            verify(database, times(1)).update(INSERT,
                    "766d27dc-6ac8-45c8-b1c8-084b4058b064", 106L, null);
        }
    }

    @Test
    void assistantModelUseFollowsDataPolicyWithoutBecomingAnEmployeePermission() {
        var database = mock(JdbcTemplate.class);
        var tokens = mock(TokenService.class);
        var permissions = mock(SysPermissionService.class);
        var normalPolicy = new AssistantAccess(database, tokens, permissions,
                "a".repeat(48), "b".repeat(48), true, false, java.util.List.of());
        var syntheticPolicy = new AssistantAccess(database, tokens, permissions,
                "a".repeat(48), "b".repeat(48), true, true, java.util.List.of(106L));
        var closedPolicy = new AssistantAccess(database, tokens, permissions,
                "a".repeat(48), "b".repeat(48), false, false, java.util.List.of());

        assertThat(normalPolicy.modelDataAllowed(106L)).isTrue();
        assertThat(normalPolicy.modelDataAllowed(107L)).isTrue();
        assertThat(syntheticPolicy.modelDataAllowed(106L)).isTrue();
        assertThat(syntheticPolicy.modelDataAllowed(107L)).isFalse();
        assertThat(closedPolicy.modelDataAllowed(106L)).isFalse();
        for (long owner : new long[]{106L, 107L}) {
            var employee = mock(LoginUser.class);
            when(permissions.loadIdentity(owner)).thenReturn(employee);
            when(employee.getPermissions()).thenReturn(owner == 106L
                    ? java.util.Set.of("workflow:process:startList") : java.util.Set.of());
            assertThat(normalPolicy.conversationOverview(owner))
                    .containsEntry("assistantAvailable", true).containsEntry("modelUseAllowed", true);
            assertThat(closedPolicy.conversationOverview(owner))
                    .containsEntry("assistantAvailable", true).containsEntry("modelUseAllowed", false);
            assertThat(AssistantAccess.mayList(employee)).isEqualTo(owner == 106L);
        }
    }
}
