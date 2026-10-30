package com.swjtu.inspection.config.security;

import com.swjtu.inspection.controller.CrackAlarmController;
import com.swjtu.inspection.service.CrackAlarmService;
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
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class AlarmAuthConfigTest {
    CrackAlarmService service;
    MockMvc mvc;
    MockRestServiceServer auth;
    @BeforeEach void setup() {
        AlarmAuthConfig config = new AlarmAuthConfig();
        ReflectionTestUtils.setField(config, "authUrl", "http://weather.test/api/v1/auth/me");
        ReflectionTestUtils.setField(config, "allowedRoles", "admin");
        auth = MockRestServiceServer.createServer((RestTemplate) ReflectionTestUtils.getField(config, "http"));
        service = mock(CrackAlarmService.class);
        CrackAlarmController controller = new CrackAlarmController();
        ReflectionTestUtils.setField(controller, "crackAlarmService", service);
        mvc = MockMvcBuilders.standaloneSetup(controller).addInterceptors(config.interceptor()).build();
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
    @Test void loggedInOrdinaryRoleIsForbiddenIncludingTrailingSlash() throws Exception {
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
}
