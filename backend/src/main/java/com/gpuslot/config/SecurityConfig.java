package com.gpuslot.config;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.security.MessageDigest;
import java.util.List;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.access.intercept.AuthorizationFilter;
import org.springframework.web.cors.CorsConfiguration;
import org.springframework.web.cors.CorsConfigurationSource;
import org.springframework.web.cors.UrlBasedCorsConfigurationSource;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * ponytail: the user API is open (callers pass userId); only /api/agent/** needs the shared X-Agent-Token.
 * Upgrade: session login with USER/ADMIN roles.
 */
@Configuration
class SecurityConfig {

    @Bean
    SecurityFilterChain chain(HttpSecurity http, @Value("${gpuslot.agent-token}") String agentToken) throws Exception {
        http.csrf(c -> c.disable())
            .cors(c -> {})
            .authorizeHttpRequests(a -> a.anyRequest().permitAll())
            .addFilterBefore(new AgentTokenFilter(agentToken), AuthorizationFilter.class);
        return http.build();
    }

    @Bean
    CorsConfigurationSource corsConfigurationSource(@Value("${gpuslot.cors-origins}") List<String> origins) {
        CorsConfiguration c = new CorsConfiguration();
        c.setAllowedOrigins(origins);
        c.setAllowedMethods(List.of("GET", "POST", "DELETE", "OPTIONS"));
        c.setAllowedHeaders(List.of("*"));
        UrlBasedCorsConfigurationSource src = new UrlBasedCorsConfigurationSource();
        src.registerCorsConfiguration("/api/**", c);
        return src;
    }

    static class AgentTokenFilter extends OncePerRequestFilter {
        private final byte[] token;
        AgentTokenFilter(String token) { this.token = token.getBytes(); }

        @Override
        protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
                throws ServletException, IOException {
            if (req.getRequestURI().startsWith("/api/agent/")) {
                String given = req.getHeader("X-Agent-Token");
                if (given == null || !MessageDigest.isEqual(token, given.getBytes())) {
                    res.sendError(HttpServletResponse.SC_UNAUTHORIZED);
                    return;
                }
            }
            chain.doFilter(req, res);
        }
    }
}
