package com.swjtu.inspection.patrol;

import org.junit.jupiter.api.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.jdbc.datasource.init.ScriptUtils;
import org.springframework.core.io.FileSystemResource;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.file.Paths;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;
import static com.swjtu.inspection.patrol.PatrolModels.*;

class PatrolServiceTest {
    JdbcTemplate db;
    PatrolService service;
    @BeforeEach void setup() throws Exception {
        DriverManagerDataSource ds=new DriverManagerDataSource("jdbc:h2:mem:"+UUID.randomUUID()+";MODE=MySQL;DB_CLOSE_DELAY=-1","sa","");
        db=new JdbcTemplate(ds);
        java.nio.file.Path root=Paths.get(System.getProperty("user.dir")).toAbsolutePath();
        while(!java.nio.file.Files.exists(root.resolve("database/inspection/migrations/20261013_robot_patrol.sql"))) root=root.getParent();
        try(java.sql.Connection c=ds.getConnection()) {
            FileSystemResource sql=new FileSystemResource(root.resolve("database/inspection/migrations/20261013_robot_patrol.sql").toFile());
            ScriptUtils.executeSqlScript(c,sql);
            ScriptUtils.executeSqlScript(c,sql); // seed and migration are repeatable.
        }
        service=new PatrolService(db,new ObjectMapper());
    }
    Route draft() {
        Route r=new Route(); r.setRobotId("go1-01");r.setName("示意路线");r.setMode("once");r.setSpeed("normal");
        for(int i=0;i<2;i++) { Waypoint p=new Waypoint();p.setId("p"+i);p.setName("Point "+i);p.setAction("inspect");p.setDwellSeconds(1);p.setX(i*1.0);r.getWaypoints().add(p); }
        return r;
    }
    @Test void persistsOrderedRouteAcrossServiceInstances() {
        Route r=service.saveRoute("go1-01",draft());
        PatrolService fresh=new PatrolService(db,new ObjectMapper());
        Route loaded=fresh.route("go1-01",r.getId());
        assertEquals("p1",loaded.getWaypoints().get(1).getId()); assertEquals("SCHEMATIC",loaded.getCoordinateSystem());
        loaded.setName("Updated"); Collections.reverse(loaded.getWaypoints()); fresh.saveRoute("go1-01",loaded);
        assertEquals("p1",service.route("go1-01",r.getId()).getWaypoints().get(0).getId());
    }
    @Test void pauseResumeCancelAndHistory() {
        Route r=service.saveRoute("go1-01",draft());Task t=service.simulate("go1-01",r.getId());
        service.advance(500); t=service.control("go1-01",t.getId(),"pause");
        service.advance(5000);assertEquals(500,service.task("go1-01",t.getId()).getElapsedMs());
        assertThrows(IllegalArgumentException.class,()->service.simulate("go1-01",r.getId()));
        service.control("go1-01",t.getId(),"resume");service.advance(500);
        assertEquals(1,service.task("go1-01",t.getId()).getCurrentWaypoint());
        service.control("go1-01",t.getId(),"cancel");service.advance(5000);
        assertEquals("CANCELLED",service.tasks("go1-01").get(0).getStatus());
        assertEquals("SIMULATION",service.tasks("go1-01").get(0).getExecutionMode());
    }
    @Test void completionSnapshotSurvivesRouteChangesAndDeletion() {
        Route r=service.saveRoute("go1-01",draft());Task t=service.simulate("go1-01",r.getId());
        r.setName("Changed");service.saveRoute("go1-01",r);
        service.advance(1000);service.advance(1000);
        t=service.task("go1-01",t.getId());assertEquals("SIMULATION_COMPLETED",t.getStatus());assertEquals(100,t.getProgress());
        assertEquals("示意路线",t.getRoute().getName());service.deleteRoute("go1-01",r.getId());
        assertEquals(1,service.tasks("go1-01").size());
        assertFalse((Boolean)((Map)new PatrolController(service).dispatch("go1-01").getData()).get("accepted"));
        assertThrows(UnsupportedOperationException.class,()->new FutureGo1MotionAdapter().visit(new Waypoint()));
    }
    @Test void loopRecoveryAndOwnership() {
        Route r=draft();r.setMode("loop");r=service.saveRoute("go1-01",r);Task t=service.simulate("go1-01",r.getId());
        service.advance(1000);service.advance(1000);t=service.task("go1-01",t.getId());
        assertEquals(1,t.getCompletedLoops());assertEquals(0,t.getCurrentWaypoint());assertEquals("RUNNING",t.getStatus());
        service.recover();assertEquals("INTERRUPTED",service.task("go1-01",t.getId()).getStatus());
        Route bad=draft();bad.setRobotId("different");assertThrows(IllegalArgumentException.class,()->service.saveRoute("go1-01",bad));
    }
    @Test void cameraConfigNeverLeaksToBrowser() {
        Camera c=new Camera();c.setId("go1-left");c.setRobotId("go1-01");c.setName("Left real");c.setPosition("left");c.setSourceType("rtsp");c.setEnabled(true);
        c.setSourceConfig(Collections.singletonMap("url","rtsp://secret:password@host/video"));service.saveCamera("go1-01",c.getId(),c);
        assertTrue(service.cameras("go1-01",false).stream().noneMatch(x->x.containsKey("sourceConfig")));
        assertTrue(service.cameras(null,true).stream().anyMatch(x->x.containsKey("sourceConfig")));
        c.setRobotId("different");assertThrows(IllegalArgumentException.class,()->service.saveCamera("go1-01",c.getId(),c));
        Camera tcp=new Camera();tcp.setId("go1-front");tcp.setRobotId("go1-01");tcp.setName("Front TCP");tcp.setPosition("front");
        tcp.setSourceType("tcp-jpeg");tcp.setEnabled(true);
        Map<String,Object> cfg=new LinkedHashMap<>();cfg.put("host","127.0.0.1");cfg.put("port",5611);cfg.put("crop","left");
        tcp.setSourceConfig(cfg);service.saveCamera("go1-01",tcp.getId(),tcp);
        Map<String,Object> stored=service.cameras(null,true).stream().filter(x->"go1-front".equals(x.get("id"))).findFirst().orElseThrow();
        assertEquals("tcp-jpeg",stored.get("sourceType"));
        assertEquals(5611,((Map)stored.get("sourceConfig")).get("port"));
        assertFalse(service.cameras("go1-01",false).stream().anyMatch(x->x.containsKey("sourceConfig")));
    }
    @Test void authenticatedHttpContracts() throws Exception {
        PatrolAuthConfig auth=new PatrolAuthConfig();
        String token=String.join("",Collections.nCopies(32,"x"));
        org.springframework.test.util.ReflectionTestUtils.setField(auth,"serviceToken",token);
        org.springframework.test.web.servlet.MockMvc mvc=org.springframework.test.web.servlet.setup.MockMvcBuilders
            .standaloneSetup(new PatrolController(service)).addInterceptors(auth.interceptor()).build();
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get("/api/robots").header("Authorization","Bearer "+token))
            .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath("$.data[0].id").value("go1-01"));
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get("/api/robots/video-sources"))
            .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.status().isUnauthorized());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get("/api/robots/video-sources/").header("Authorization","Bearer ordinary-browser-token"))
            .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.status().isUnauthorized());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get("/api/robots/video-sources").header("Authorization","Bearer "+token))
            .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath("$.data[0].sourceConfig").exists());
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put("/api/robots/go1-01/patrol-route")
            .header("Authorization","Bearer "+token).contentType("application/json").content(new ObjectMapper().writeValueAsString(draft())))
            .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath("$.code").value(200));
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get("/api/robots/go1-01/patrol-route").header("Authorization","Bearer "+token))
            .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath("$.data.waypoints[1].id").value("p1"));
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post("/api/robots/go1-01/patrol/dispatch").header("Authorization","Bearer "+token))
            .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath("$.data.accepted").value(false));
    }
}
