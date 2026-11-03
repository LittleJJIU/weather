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

/** Verify Weather identity for alarm reads and require admin for legacy user administration. */
@Configuration
public class AlarmAuthConfig implements WebMvcConfigurer {
    @Value("${WEATHER_AUTH_URL:http://127.0.0.1:8002/api/v1/auth/me}")
    private String authUrl;
    @Value("${INSPECTION_ALARM_ALLOWED_ROLES:admin,user}")
    private String allowedRoles;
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
                if (!alarmRead && !userAdmin) return true;
                String authorization = req.getHeader("Authorization");
                if (authorization == null || !authorization.startsWith("Bearer ")) {
                    return reject(res, 401, "需要登录才能查询告警");
                }
                Map user;
                try {
                    HttpHeaders headers = new HttpHeaders();
                    headers.set("Authorization", authorization);
                    user = http.exchange(authUrl, HttpMethod.GET, new HttpEntity<>(headers), Map.class).getBody();
                } catch (Exception error) {
                    return reject(res, 401, "无法验证告警查询身份");
                }
                if (user == null || !(user.get("id") instanceof Number) || !(user.get("username") instanceof String)) {
                    return reject(res, 401, "无效的用户身份");
                }
                boolean allowed = Arrays.stream(allowedRoles.split(","))
                        .map(String::trim).filter(role -> role.equals("admin") || role.equals("user"))
                        .anyMatch(role -> role.equals(user.get("role")));
                if (userAdmin) allowed = "admin".equals(user.get("role"));
                if (!allowed) return reject(res, 403, "当前用户没有告警查询权限");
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
