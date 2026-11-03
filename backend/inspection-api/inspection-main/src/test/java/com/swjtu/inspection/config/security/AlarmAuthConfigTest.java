package com.swjtu.inspection.config.security;

import com.swjtu.inspection.controller.CrackAlarmController;
import com.swjtu.inspection.controller.UserController;
import com.swjtu.inspection.service.CrackAlarmService;
import com.swjtu.inspection.service.UserService;
import com.swjtu.inspection.vo.PageVO;
import org.junit.jupiter.api.*;
import org.springframework.http.*;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.client.RestTemplate;

import java.util.Collections;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.response.MockRestResponseCreators.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class AlarmAuthConfigTest {
    CrackAlarmService service;
    MockMvc mvc;
    MockRestServiceServer auth;
    AlarmAuthConfig config;
    UserService users;
    @BeforeEach void setup() throws Exception {
        config = new AlarmAuthConfig();
        ReflectionTestUtils.setField(config, "authUrl", "http://weather.test/api/v1/auth/me");
        String expression = AlarmAuthConfig.class.getDeclaredField("allowedRoles")
                .getAnnotation(org.springframework.beans.factory.annotation.Value.class).value();
        ReflectionTestUtils.setField(config, "allowedRoles", expression.substring(expression.indexOf(':') + 1, expression.length() - 1));
        auth = MockRestServiceServer.createServer((RestTemplate) ReflectionTestUtils.getField(config, "http"));
        service = mock(CrackAlarmService.class);
        CrackAlarmController controller = new CrackAlarmController();
        ReflectionTestUtils.setField(controller, "crackAlarmService", service);
        users = mock(UserService.class);
        UserController userController = new UserController();
        ReflectionTestUtils.setField(userController, "userService", users);
        mvc = MockMvcBuilders.standaloneSetup(controller, userController).addInterceptors(config.interceptor()).build();
    }
    @Test void missingLoginAndServiceTokenCannotBypassIdentityCheck() throws Exception {
        mvc.perform(get("/api/getAlarms")).andExpect(status().isUnauthorized());
        verifyNoInteractions(service);
        auth.expect(requestTo("http://weather.test/api/v1/auth/me"))
                .andRespond(withStatus(HttpStatus.UNAUTHORIZED));
        mvc.perform(get("/api/getAlarms").header("Authorization", "Bearer service-token"))
                .andExpect(status().isUnauthorized());
        verifyNoInteractions(service);
        auth.verify();
    }
    @Test void ordinaryUserCanReadAlarmsIncludingTrailingSlash() throws Exception {
        auth.expect(header("Authorization", "Bearer ordinary-token"))
                .andRespond(withSuccess("{\"id\":17,\"username\":\"ordinary\",\"role\":\"user\"}", MediaType.APPLICATION_JSON));
        when(service.getAlarm(null, null, null, null, 1, 5, false))
                .thenReturn(PageVO.builder().total(0L).records(Collections.emptyList()).build());
        mvc.perform(get("/api/getAlarms/").param("page", "1").param("size", "5")
                .header("Authorization", "Bearer ordinary-token"))
                .andExpect(status().isOk());
        verify(service).getAlarm(null, null, null, null, 1, 5, false);
        auth.verify();
    }
    @Test void explicitlyRestrictedAllowlistCanStillDenyOrdinaryUser() throws Exception {
        ReflectionTestUtils.setField(config, "allowedRoles", "admin");
        auth.expect(header("Authorization", "Bearer ordinary-token"))
                .andRespond(withSuccess("{\"id\":17,\"username\":\"ordinary\",\"role\":\"user\"}", MediaType.APPLICATION_JSON));
        mvc.perform(get("/api/getAlarms/").header("Authorization", "Bearer ordinary-token"))
                .andExpect(status().isForbidden());
        verifyNoInteractions(service);
        auth.verify();
    }
    @Test void adminForwardsTimePaginationAndCrackFilterAndPreservesTotal() throws Exception {
        auth.expect(header("Authorization", "Bearer admin-token"))
                .andRespond(withSuccess("{\"id\":17,\"username\":\"admin\",\"role\":\"admin\"}", MediaType.APPLICATION_JSON));
        when(service.getAlarm("2026-10-23 12:30:00", "2026-10-30 12:30:00", null, null, 1, 5, true))
                .thenReturn(PageVO.builder().total(25L).current(1L).size(5L).pages(5L)
                        .records(Collections.emptyList()).build());
        mvc.perform(get("/api/getAlarms").header("Authorization", "Bearer admin-token")
                .param("startTime", "2026-10-23 12:30:00").param("endTime", "2026-10-30 12:30:00")
                .param("page", "1").param("size", "5").param("cracksOnly", "true"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.total").value(25));
        verify(service).getAlarm("2026-10-23 12:30:00", "2026-10-30 12:30:00", null, null, 1, 5, true);
        auth.verify();
    }
    @Test void identityServiceFailureAndMalformedIdentityFailClosed() throws Exception {
        auth.expect(requestTo("http://weather.test/api/v1/auth/me")).andRespond(withServerError());
        mvc.perform(get("/api/getAlarms").header("Authorization", "Bearer expired"))
                .andExpect(status().isUnauthorized());
        verifyNoInteractions(service);
    }
    @Test void unrelatedReadEndpointKeepsExistingContract() throws Exception {
        mvc.perform(get("/api/getCrackTrend")).andExpect(status().isOk());
        verify(service).getCrackTrend();
    }

    @Test void ordinaryUserCannotAdministerUsersWithSpoofedUserId() throws Exception {
        for (String path : new String[]{"getUsers", "getUsersId", "updateUser", "addUser", "delUser", "permissionVerification"}) {
            auth.expect(header("Authorization", "Bearer ordinary-token"))
                    .andRespond(withSuccess("{\"id\":17,\"username\":\"ordinary\",\"role\":\"user\"}", MediaType.APPLICATION_JSON));
        }
        for (String path : new String[]{"getUsers", "getUsersId"}) {
            mvc.perform(get("/api/user/" + path).header("Authorization", "Bearer ordinary-token"))
                    .andExpect(status().isForbidden());
        }
        for (String path : new String[]{"updateUser", "addUser", "delUser", "permissionVerification"}) {
            mvc.perform(post("/api/user/" + path).param("userId", "1").param("dataId", "1")
                    .header("Authorization", "Bearer ordinary-token")).andExpect(status().isForbidden());
        }
        verifyNoInteractions(users);
        auth.verify();
    }

    @Test void userAdministrationRequiresLoginAndAllowsVerifiedAdmin() throws Exception {
        mvc.perform(post("/api/user/addUser").param("userId", "1")).andExpect(status().isUnauthorized());
        verifyNoInteractions(users);
        auth.expect(header("Authorization", "Bearer admin-token"))
                .andRespond(withSuccess("{\"id\":1,\"username\":\"admin\",\"role\":\"admin\"}", MediaType.APPLICATION_JSON));
        when(users.getAllUsers()).thenReturn(Collections.emptyList());
        mvc.perform(get("/api/user/getUsers").header("Authorization", "Bearer admin-token"))
                .andExpect(status().isOk());
        verify(users).getAllUsers();
        auth.verify();
    }

    @Test void unknownRoleCannotBeGrantedAlarmAccessByConfiguration() throws Exception {
        ReflectionTestUtils.setField(config, "allowedRoles", "admin,user,guest");
        auth.expect(requestTo("http://weather.test/api/v1/auth/me"))
                .andRespond(withSuccess("{\"id\":18,\"username\":\"guest\",\"role\":\"guest\"}", MediaType.APPLICATION_JSON));
        mvc.perform(get("/api/getAlarms").header("Authorization", "Bearer guest-token"))
                .andExpect(status().isForbidden());
        verifyNoInteractions(service);
        auth.verify();
    }
}
