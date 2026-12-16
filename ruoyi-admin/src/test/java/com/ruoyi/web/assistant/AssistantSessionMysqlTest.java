package com.ruoyi.web.assistant;

import com.ruoyi.common.testsupport.WorkflowMysqlTargetGuard;
import com.ruoyi.common.utils.uuid.IdUtils;
import com.ruoyi.common.core.domain.entity.SysUser;
import com.ruoyi.common.core.domain.model.LoginUser;
import com.ruoyi.framework.web.service.SysPermissionService;
import com.ruoyi.framework.web.service.TokenService;
import java.util.UUID;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.junit.jupiter.api.Assumptions.assumeTrue;
import static org.mockito.Mockito.*;

class AssistantSessionMysqlTest {
    @Test
    void durableOrderDuplicatePayloadAndAtomicReceipt() {
        String url=System.getenv("WORKFLOW_MYSQL_TEST_URL");
        assumeTrue(url!=null,"registered MySQL required");
        WorkflowMysqlTargetGuard.verify(url);
        var source=new DriverManagerDataSource(url,System.getenv("WORKFLOW_MYSQL_TEST_USERNAME"),
                System.getenv("WORKFLOW_MYSQL_TEST_PASSWORD"));
        var db=new JdbcTemplate(source);
        var identities=mock(SysPermissionService.class);
        var tokens=mock(TokenService.class);
        var access=new AssistantAccess(db,tokens,identities,"x".repeat(32),"y".repeat(32),true,false,java.util.List.of());
        new TransactionTemplate(new DataSourceTransactionManager(source)).executeWithoutResult(status->{
            var owner=employee(db,UUID.randomUUID().toString());
            var login=new LoginUser(owner,100L,new SysUser(),Set.of(AssistantAccess.TOOL));
            login.setToken("synthetic-session-test");
            when(identities.loadIdentity(owner)).thenReturn(login);
            when(tokens.readOriginalLogin(login.getToken())).thenReturn(login);
            when(tokens.deriveAes256Key("assistant-auth-scope")).thenReturn(new javax.crypto.spec.SecretKeySpec(new byte[32],"AES"));
            var empty=access.createSession(owner);
            var input=UUID.randomUUID().toString();
            var first=access.assign(login,null,input,"合成原文一");
            var session=first.sessionId();
            assertThat(access.assign(login,null,input,"合成原文一")).isEqualTo(first);
            assertThatThrownBy(()->access.assign(login,null,input,"首条内容不同"))
                    .isInstanceOf(org.springframework.web.server.ResponseStatusException.class);
            assertThat(access.assign(login,session,input,"合成原文一")).isEqualTo(first);
            assertThatThrownBy(()->access.assign(login,session,input,"相同标识不同原文"))
                    .isInstanceOf(org.springframework.web.server.ResponseStatusException.class);
            var second=access.assign(login,session,UUID.randomUUID().toString(),"合成原文二");
            assertThat(access.pendingText()).contains(first).doesNotContain(second);
            assertThat(access.startDelivery(first)).isTrue();
            assertThat(access.admit(first,null)).isTrue();
            assertThat(access.admit(first,null)).isFalse();
            var context=access.context(access.verify(first.eventId(),session,false));
            assertThat(context).containsEntry("content","合成原文一");
            assertThat(access.startDelivery(first)).isTrue();
            assertThat(access.context(access.verify(first.eventId(),session,false))).isEqualTo(context);
            String ref=first.eventId()+"/reply";
            access.acceptResult(first,ref,"合成原答复");
            access.acceptResult(first,ref,"冲突重投内容");
            assertThat(access.received(first)).isTrue();
            assertThat(access.pendingText()).doesNotContain(first).contains(second);
            assertThat(access.admit(second,null)).isFalse();
            assertThat(access.admit(second,first.eventId())).isTrue();
            assertThat(access.history(owner,session).get(0)).containsEntry("reply","合成原答复");
            var overview = access.conversationOverview(owner);
            assertThat(overview).containsEntry("assistantAvailable", true).containsEntry("modelUseAllowed", true);
            assertThat(overview.get("sessions").toString()).contains(session, "合成原文一", "lastActivityAt").doesNotContain(empty);
            var restrictedAccess = new AssistantAccess(db,tokens,identities,"x".repeat(32),"y".repeat(32),true,true,java.util.List.of());
            var restricted = restrictedAccess.conversationOverview(owner);
            assertThat(restricted).containsEntry("assistantAvailable", true).containsEntry("modelUseAllowed", false);
            assertThat(restricted.get("modelUseReason").toString()).contains("合成演示");
            assertThat(restricted.get("sessions").toString()).contains(session, "合成原文一");
            assertThat(restrictedAccess.history(owner,session).get(0))
                    .containsEntry("content", "合成原文一").containsEntry("reply", "合成原答复");
            assertThatThrownBy(()->access.renameSession(owner+1,session,"越权"))
                    .isInstanceOf(org.springframework.web.server.ResponseStatusException.class);
            assertThatThrownBy(()->access.deleteSession(owner+1,session))
                    .isInstanceOf(org.springframework.web.server.ResponseStatusException.class);
            assertThat(access.deleteSession(owner,session)).isFalse();
            access.acceptResult(second,second.eventId()+"/reply","合成第二次答复");
            access.renameSession(owner,session,"新的标题");
            assertThat(access.conversationOverview(owner).get("sessions").toString()).contains("新的标题");
            assertThat(access.history(owner,session).get(0)).containsEntry("content","合成原文一");
            assertThat(access.deleteSession(owner,session)).isTrue();
            assertThat(access.conversationOverview(owner).get("sessions")).isEqualTo(java.util.List.of());
            assertThat(access.sessions(owner)).containsExactly(empty);
            assertThat(access.received(first)).isTrue();
            assertThatThrownBy(()->access.assign(login,null,input,"合成原文一"))
                    .isInstanceOf(org.springframework.web.server.ResponseStatusException.class);
            assertThatThrownBy(()->access.history(owner,session)).isInstanceOf(org.springframework.web.server.ResponseStatusException.class);
            assertThatThrownBy(()->access.history(owner+1,session)).isInstanceOf(org.springframework.web.server.ResponseStatusException.class);
            verify(tokens,never()).createToken(any());
            status.setRollbackOnly();
        });
    }

    @Test
    void realPrimaryKeyCollisionPreservesBothOwners() {
        String url=System.getenv("WORKFLOW_MYSQL_TEST_URL");
        assumeTrue(url!=null,"registered MySQL required");
        WorkflowMysqlTargetGuard.verify(url);
        var source=new DriverManagerDataSource(url,System.getenv("WORKFLOW_MYSQL_TEST_USERNAME"),
                System.getenv("WORKFLOW_MYSQL_TEST_PASSWORD"));
        var db=new JdbcTemplate(source);
        var access=new AssistantAccess(db,mock(TokenService.class),mock(SysPermissionService.class),
                "x".repeat(32),"y".repeat(32),false,false,java.util.List.of());
        var first=UUID.randomUUID().toString();
        var second=UUID.randomUUID().toString();
        var tx=new TransactionTemplate(new DataSourceTransactionManager(source));
        tx.executeWithoutResult(status->{
            long ownerA=employee(db,first), ownerB=employee(db,second);
            try (var generator=mockStatic(IdUtils.class)) {
                generator.when(IdUtils::randomUUID).thenReturn(first,first,second);
                assertThat(access.createSession(ownerA)).isEqualTo(first);
                assertThat(access.createSession(ownerB)).isEqualTo(second);
                assertThat(db.queryForObject("SELECT owner_id FROM wf_assistant_session WHERE session_id=?",Long.class,first)).isEqualTo(ownerA);
                assertThat(db.queryForObject("SELECT owner_id FROM wf_assistant_session WHERE session_id=?",Long.class,second)).isEqualTo(ownerB);
            }
            status.setRollbackOnly();
        });
        assertThat(db.queryForObject("SELECT COUNT(*) FROM wf_assistant_session WHERE session_id IN (?,?)",
                Integer.class,first,second)).isZero();
    }

    private long employee(JdbcTemplate db,String id) {
        String name="t2_h1_"+id.substring(0,16);
        db.update("INSERT INTO sys_user(user_name,nick_name,status,del_flag) VALUES(?,?,'1','0')",name,"T2合成员工");
        return db.queryForObject("SELECT user_id FROM sys_user WHERE user_name=?",Long.class,name);
    }
}
