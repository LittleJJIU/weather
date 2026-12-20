package com.swjtu.inspection.config.security;

import com.swjtu.inspection.controller.CrackAlarmController;
import com.swjtu.inspection.controller.UserController;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.*;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.*;

import javax.servlet.http.*;
import java.util.Arrays;
import java.util.Map;
import java.net.URI;

/** Verify Weather identity for alarm reads and writes and require admin for legacy user administration. */
@Configuration
public class AlarmAuthConfig implements WebMvcConfigurer {
    @Value("${WEATHER_AUTH_URL:http://127.0.0.1:8002/api/v1/auth/me}")
    private String authUrl;
    @Value("${INSPECTION_ALARM_ALLOWED_ROLES:admin,user}")
    private String allowedRoles;
    @Value("${INSPECTION_ALARM_WRITE_ALLOWED_ROLES:admin}")
    private String writeRoles = "admin";
    private static final java.util.Set<String> WRITES = new java.util.HashSet<>(Arrays.asList(
            "addAlarm", "updateAlarmHandle", "saveSegmentedImage", "saveBatchSegmentedImage",
            "saveSegmentedVideo", "saveAgentImage"));
    private final RestTemplate http;

    public AlarmAuthConfig() {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(2000);
        factory.setReadTimeout(3000);
        http = new RestTemplate(factory);
    }

    public void addInterceptors(InterceptorRegistry registry) {
        // Resolve the handler, not just one URL spelling (including trailing slashes).
        registry.addInterceptor(interceptor()).addPathPatterns("/**");
    }

    public boolean consumeGrant(String authorization, String grant, Map<String, Object> payload) {
        HttpHeaders headers = new HttpHeaders();
        headers.set("Authorization", authorization);
        headers.set("X-Alarm-Grant", grant);
        try {
            URI endpoint = URI.create(authUrl).resolve("../agent/inspection/internal/alarm-consume");
            Map result = http.postForObject(endpoint, new HttpEntity<>(payload, headers), Map.class);
            return result != null && Boolean.TRUE.equals(result.get("consumed"));
        } catch (RuntimeException unavailable) {
            return false;
        }
    }

    HandlerInterceptor interceptor() {
        return new HandlerInterceptor() {
            public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) throws Exception {
                if (!(handler instanceof HandlerMethod)) return true;
                HandlerMethod method = (HandlerMethod) handler;
                boolean alarmRead = CrackAlarmController.class.isAssignableFrom(method.getBeanType())
                        && "getAll".equals(method.getMethod().getName());
                // Legacy userId parameters are not authentication. All legacy user
                // administration requires a verified Weather admin before dispatch.
                boolean userAdmin = UserController.class.isAssignableFrom(method.getBeanType())
                        && !"login".equals(method.getMethod().getName());
                boolean alarmWrite = CrackAlarmController.class.isAssignableFrom(method.getBeanType())
                        && WRITES.contains(method.getMethod().getName());
                if (!alarmRead && !alarmWrite && !userAdmin) return true;
                String authorization = req.getHeader("Authorization");
                if (authorization == null || !authorization.startsWith("Bearer ")) {
                    return reject(res, 401, "请先登录");
                }
                Map user;
                try {
                    HttpHeaders headers = new HttpHeaders();
                    headers.set("Authorization", authorization);
                    user = http.exchange(authUrl, HttpMethod.GET, new HttpEntity<>(headers), Map.class).getBody();
                } catch (Exception error) {
                    return reject(res, 401, "无法验证身份");
                }
                if (user == null || !(user.get("id") instanceof Number) || !(user.get("username") instanceof String)) {
                    return reject(res, 401, "无效的用户身份");
                }
                boolean allowed = Arrays.stream((alarmWrite ? writeRoles : allowedRoles).split(","))
                        .map(String::trim).filter(role -> role.equals("admin") || role.equals("user"))
                        .anyMatch(role -> role.equals(user.get("role")));
                if (userAdmin) allowed = "admin".equals(user.get("role"));
                if (!allowed) return reject(res, 403, "当前用户没有此操作权限");
                return true;
            }
        };
    }

    private static boolean reject(HttpServletResponse response, int status, String message) throws Exception {
        response.setStatus(status);
        response.setContentType("application/json;charset=UTF-8");
        response.getWriter().write("{\"code\":" + status + ",\"message\":\"" + message + "\",\"data\":null}");
        return false;
    }
}
