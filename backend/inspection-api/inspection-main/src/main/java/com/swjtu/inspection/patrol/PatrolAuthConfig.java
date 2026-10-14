package com.swjtu.inspection.patrol;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.*;
import org.springframework.web.client.RestTemplate;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.config.annotation.*;
import javax.servlet.http.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Map;

/** Protects only the new patrol endpoints, preserving existing upload/alarm contracts. */
@Configuration
public class PatrolAuthConfig implements WebMvcConfigurer {
    @Value("${ROBOT_VIDEO_SERVICE_TOKEN:}") private String serviceToken;
    @Value("${WEATHER_AUTH_URL:http://127.0.0.1:8002/api/v1/auth/me}") private String authUrl;
    private final RestTemplate http;
    public PatrolAuthConfig() {
        SimpleClientHttpRequestFactory f=new SimpleClientHttpRequestFactory(); f.setConnectTimeout(2000); f.setReadTimeout(3000);
        http=new RestTemplate(f);
    }
    public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(interceptor()).addPathPatterns("/api/robots", "/api/robots/**");
    }
    HandlerInterceptor interceptor() {
        return new HandlerInterceptor() {
            public boolean preHandle(HttpServletRequest req,HttpServletResponse res,Object handler) throws Exception {
                String auth=req.getHeader("Authorization");
                boolean internal=serviceToken.length()>=32 && auth!=null && MessageDigest.isEqual(
                    ("Bearer "+serviceToken).getBytes(StandardCharsets.UTF_8),auth.getBytes(StandardCharsets.UTF_8));
                // Check the resolved handler, so trailing slash / encoded paths cannot bypass permissions.
                String method=handler instanceof HandlerMethod ? ((HandlerMethod)handler).getMethod().getName() : "";
                boolean configRead="videoSources".equals(method);
                boolean configWrite="camera".equals(method);
                if(internal) return true;
                if(!configRead && auth!=null && auth.startsWith("Bearer ")) {
                    try {
                        HttpHeaders h=new HttpHeaders(); h.set("Authorization",auth);
                        Map user=http.exchange(authUrl,HttpMethod.GET,new HttpEntity<>(h),Map.class).getBody();
                        if(user!=null && (!configWrite || "admin".equals(user.get("role")))) return true;
                    } catch(Exception ignored) {}
                }
                res.setStatus(401); res.setContentType("application/json;charset=UTF-8");
                res.getWriter().write("{\"code\":401,\"message\":\"需要登录；视频源配置读取仅允许服务身份，修改需管理员\",\"data\":null}"); return false;
            }
        };
    }
}
