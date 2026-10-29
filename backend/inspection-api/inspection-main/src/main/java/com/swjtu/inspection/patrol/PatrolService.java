package com.swjtu.inspection.patrol;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.scheduling.annotation.Scheduled;
import javax.annotation.PostConstruct;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.*;
import static com.swjtu.inspection.patrol.PatrolModels.*;

@Service
public class PatrolService {
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private final MotionAdapter motion = new MockMotionAdapter();
    private long lastTick = System.nanoTime();
    public PatrolService(JdbcTemplate db, ObjectMapper json) { this.db = db; this.json = json; }
    private Timestamp now() { return Timestamp.from(Instant.now()); }
    private String encode(Object value) {
        try { return json.writeValueAsString(value); }
        catch (Exception e) { throw new IllegalArgumentException("无效的数据", e); }
    }
    private <T> T decode(String value, Class<T> type) {
        try { return json.readValue(value, type); }
        catch (Exception e) { throw new IllegalStateException("存储数据无法读取", e); }
    }
    public void requireRobot(String robot) {
        if (db.queryForObject("SELECT COUNT(*) FROM robot_device WHERE id=?", Integer.class, robot) == 0)
            throw new IllegalArgumentException("机器狗不存在");
    }
    public List<Map<String,Object>> robots() {
        return db.query("SELECT id,name,status,location FROM robot_device ORDER BY id", (rs,n) -> {
            Map<String,Object> r = new LinkedHashMap<>();
            for(String field:Arrays.asList("id","name","status","location")) r.put(field,rs.getString(field));
            return r;
        });
    }
    public List<Map<String,Object>> cameras(String robot, boolean internal) {
        if (robot != null) requireRobot(robot);
        List<Map<String,Object>> result = db.query(robot == null ? "SELECT * FROM robot_camera ORDER BY robot_id,position" :
                "SELECT * FROM robot_camera WHERE robot_id=? ORDER BY position", (rs, n) -> {
            Map<String,Object> c = new LinkedHashMap<>();
            c.put("id",rs.getString("id")); c.put("robotId",rs.getString("robot_id"));
            c.put("name",rs.getString("name")); c.put("position",rs.getString("position"));
            c.put("sourceType",rs.getString("source_type")); c.put("enabled",rs.getBoolean("enabled"));
            c.put("unavailableReason",rs.getString("unavailable_reason"));
            if (internal) c.put("sourceConfig",decode(rs.getString("source_config"),Map.class));
            return c;
        }, robot == null ? new Object[]{} : new Object[]{robot});
        return result;
    }
    @Transactional public void saveCamera(String robot, String id, Camera c) {
        requireRobot(robot);
        if (!robot.equals(c.getRobotId()) || !id.equals(c.getId())) throw new IllegalArgumentException("摄像头归属不一致");
        if (!Arrays.asList("left","right","front","chin","bottom").contains(c.getPosition()) ||
            !Arrays.asList("demo","http-mjpeg","rtsp","udp-bridge","tcp-jpeg").contains(c.getSourceType()))
            throw new IllegalArgumentException("无效的视频源类型或位置");
        if (c.getName() == null || c.getName().trim().isEmpty() || c.getName().length()>100)
            throw new IllegalArgumentException("请填写摄像头名称");
        List<String> owners = db.queryForList("SELECT robot_id FROM robot_camera WHERE id=?",String.class,id);
        if (!owners.isEmpty() && !robot.equals(owners.get(0))) throw new IllegalArgumentException("摄像头已属于其他机器狗");
        String cfg = encode(c.getSourceConfig() == null ? Collections.emptyMap() : c.getSourceConfig());
        if (cfg.length()>8192) throw new IllegalArgumentException("视频源配置过长");
        if (owners.isEmpty()) db.update("INSERT INTO robot_camera(id,robot_id,name,position,source_type,source_config,enabled,unavailable_reason,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                id,robot,c.getName(),c.getPosition(),c.getSourceType(),cfg,c.isEnabled(),c.getUnavailableReason(),now(),now());
        else db.update("UPDATE robot_camera SET name=?,position=?,source_type=?,source_config=?,enabled=?,unavailable_reason=?,updated_at=? WHERE id=? AND robot_id=?",
                c.getName(),c.getPosition(),c.getSourceType(),cfg,c.isEnabled(),c.getUnavailableReason(),now(),id,robot);
    }
    public List<Route> routes(String robot) {
        requireRobot(robot);
        return db.query("SELECT * FROM patrol_route WHERE robot_id=? ORDER BY updated_at DESC,id", (rs,n) -> {
            Route r = new Route(); r.setId(rs.getString("id")); r.setRobotId(robot);
            r.setName(rs.getString("name")); r.setMode(rs.getString("mode")); r.setSpeed(rs.getString("speed"));
            r.setUpdatedAt(rs.getTimestamp("updated_at").toInstant().toString());
            r.setWaypoints(db.query("SELECT * FROM patrol_waypoint WHERE route_id=? ORDER BY sequence_num", (w,i) -> {
                Waypoint p = new Waypoint(); p.setId(w.getString("id")); p.setName(w.getString("name"));
                p.setX((Double)w.getObject("x")); p.setY((Double)w.getObject("y"));
                p.setAction(w.getString("action")); p.setDwellSeconds(w.getInt("dwell_seconds")); p.setNote(w.getString("note")); return p;
            },r.getId())); return r;
        },robot);
    }
    public Route route(String robot, String id) {
        return routes(robot).stream().filter(r -> r.getId().equals(id)).findFirst().orElseThrow(() -> new IllegalArgumentException("路线不存在"));
    }
    @Transactional public synchronized Route saveRoute(String robot, Route r) {
        requireRobot(robot);
        if (!robot.equals(r.getRobotId()) || !"SCHEMATIC".equals(r.getCoordinateSystem())) throw new IllegalArgumentException("仅支持所属机器狗的示意坐标路线");
        if (r.getName()==null || r.getName().trim().isEmpty() || r.getName().length()>100 ||
            !Arrays.asList("once","loop").contains(r.getMode()) || !Arrays.asList("slow","normal","fast").contains(r.getSpeed()))
            throw new IllegalArgumentException("路线参数无效");
        if (r.getWaypoints()==null || r.getWaypoints().isEmpty() || r.getWaypoints().size()>200) throw new IllegalArgumentException("途经点数量应在 1–200 之间");
        Set<String> ids = new HashSet<>();
        for (Waypoint p:r.getWaypoints()) {
            if (p==null || p.getId()==null || p.getId().length()>64 || !ids.add(p.getId()) || p.getName()==null || p.getName().trim().isEmpty() || p.getName().length()>100 ||
                !Arrays.asList("inspect","photo","crack-detect","wait").contains(p.getAction()) || p.getDwellSeconds()<0 || p.getDwellSeconds()>3600 ||
                (p.getX()!=null && !Double.isFinite(p.getX())) || (p.getY()!=null && !Double.isFinite(p.getY())) || (p.getNote()!=null && p.getNote().length()>500))
                throw new IllegalArgumentException("途经点参数无效");
        }
        boolean insert = r.getId()==null || r.getId().isEmpty();
        if (insert) r.setId(UUID.randomUUID().toString()); else route(robot,r.getId());
        if (insert) db.update("INSERT INTO patrol_route(id,robot_id,name,mode,speed,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",r.getId(),robot,r.getName(),r.getMode(),r.getSpeed(),now(),now());
        else db.update("UPDATE patrol_route SET name=?,mode=?,speed=?,updated_at=? WHERE id=? AND robot_id=?",r.getName(),r.getMode(),r.getSpeed(),now(),r.getId(),robot);
        db.update("DELETE FROM patrol_waypoint WHERE route_id=?",r.getId());
        int i=0;
        for (Waypoint p:r.getWaypoints()) db.update("INSERT INTO patrol_waypoint(route_id,sequence_num,id,name,x,y,action,dwell_seconds,note) VALUES(?,?,?,?,?,?,?,?,?)",r.getId(),i++,p.getId(),p.getName(),p.getX(),p.getY(),p.getAction(),p.getDwellSeconds(),p.getNote());
        return route(robot,r.getId());
    }
    @Transactional public synchronized void deleteRoute(String robot, String id) {
        route(robot,id);
        if (db.queryForObject("SELECT COUNT(*) FROM patrol_task WHERE route_id=? AND status IN ('RUNNING','PAUSED')",Integer.class,id)>0)
            throw new IllegalArgumentException("请先取消该路线的活动模拟任务");
        db.update("DELETE FROM patrol_waypoint WHERE route_id=?",id);
        db.update("DELETE FROM patrol_route WHERE id=? AND robot_id=?",id,robot);
    }
    private Task taskRow(java.sql.ResultSet rs) throws java.sql.SQLException {
        Task t=new Task(); t.setId(rs.getString("id")); t.setRobotId(rs.getString("robot_id")); t.setRouteId(rs.getString("route_id"));
        t.setStatus(rs.getString("status")); t.setExecutionMode(rs.getString("execution_mode")); t.setRoute(decode(rs.getString("route_snapshot"),Route.class));
        t.setCurrentWaypoint(rs.getInt("current_waypoint")); t.setWaypointElapsedMs(rs.getLong("waypoint_elapsed_ms")); t.setElapsedMs(rs.getLong("elapsed_ms"));
        t.setCompletedLoops(rs.getInt("completed_loops")); t.setErrorMessage(rs.getString("error_message"));
        t.setCreatedAt(rs.getTimestamp("created_at").toInstant().toString()); t.setUpdatedAt(rs.getTimestamp("updated_at").toInstant().toString());
        t.setProgress("SIMULATION_COMPLETED".equals(t.getStatus()) ? 100 : Math.min(99,100.0*t.getCurrentWaypoint()/t.getRoute().getWaypoints().size())); return t;
    }
    public List<Task> tasks(String robot) {
        requireRobot(robot);
        return db.query("SELECT * FROM patrol_task WHERE robot_id=? ORDER BY created_at DESC LIMIT 100",(rs,n)->taskRow(rs),robot);
    }
    public Task task(String robot,String id) {
        List<Task> ts=db.query("SELECT * FROM patrol_task WHERE id=? AND robot_id=?",(rs,n)->taskRow(rs),id,robot);
        if(ts.isEmpty()) throw new IllegalArgumentException("任务不存在"); return ts.get(0);
    }
    @Transactional public synchronized Task simulate(String robot,String routeId) {
        Route r=route(robot,routeId);
        if(db.queryForObject("SELECT COUNT(*) FROM patrol_task WHERE robot_id=? AND status IN ('RUNNING','PAUSED')",Integer.class,robot)>0)
            throw new IllegalArgumentException("已有活动模拟任务，请先继续或取消");
        String id=UUID.randomUUID().toString();
        db.update("INSERT INTO patrol_task(id,robot_id,route_id,execution_mode,status,route_snapshot,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",id,robot,routeId,motion.executionMode(),"RUNNING",encode(r),now(),now());
        return task(robot,id);
    }
    @Transactional public synchronized Task control(String robot,String id,String action) {
        Task t=task(robot,id); String next;
        if("pause".equals(action) && "RUNNING".equals(t.getStatus())) next="PAUSED";
        else if("resume".equals(action) && "PAUSED".equals(t.getStatus())) next="RUNNING";
        else if("cancel".equals(action) && Arrays.asList("RUNNING","PAUSED").contains(t.getStatus())) next="CANCELLED";
        else throw new IllegalArgumentException("当前状态不允许该操作");
        db.update("UPDATE patrol_task SET status=?,updated_at=? WHERE id=? AND robot_id=?",next,now(),id,robot);return task(robot,id);
    }
    @PostConstruct public void recover() {
        try { db.update("UPDATE patrol_task SET status='INTERRUPTED',error_message='服务重启，中断模拟；请创建新任务',updated_at=? WHERE execution_mode='SIMULATION' AND status IN ('RUNNING','PAUSED')",now()); }
        catch (org.springframework.dao.DataAccessException ignored) { /* Missing migration never prevents legacy service startup. */ }
    }
    @Scheduled(fixedDelay=250) @Transactional public synchronized void tick() {
        long stamp=System.nanoTime(); long delta=Math.min(1000,Math.max(0,(stamp-lastTick)/1000000)); lastTick=stamp;
        try { advance(delta); } catch (org.springframework.dao.DataAccessException ignored) { /* Migration is applied manually. */ }
    }
    // Explicit delta makes timing deterministic for tests. No coordinates or speeds are sent anywhere.
    void advance(long delta) {
        for(Task t:db.query("SELECT * FROM patrol_task WHERE execution_mode='SIMULATION' AND status='RUNNING'",(rs,n)->taskRow(rs))) {
            t.setElapsedMs(t.getElapsedMs()+delta); t.setWaypointElapsedMs(t.getWaypointElapsedMs()+delta);
            Waypoint p=t.getRoute().getWaypoints().get(t.getCurrentWaypoint());
            if(t.getWaypointElapsedMs()>=Math.max(250,p.getDwellSeconds()*1000L)) {
                motion.visit(p); t.setWaypointElapsedMs(0); t.setCurrentWaypoint(t.getCurrentWaypoint()+1);
                if(t.getCurrentWaypoint()>=t.getRoute().getWaypoints().size()) {
                    t.setCompletedLoops(t.getCompletedLoops()+1);
                    if("loop".equals(t.getRoute().getMode())) t.setCurrentWaypoint(0);
                    else t.setStatus("SIMULATION_COMPLETED");
                }
            }
            db.update("UPDATE patrol_task SET status=?,current_waypoint=?,waypoint_elapsed_ms=?,elapsed_ms=?,completed_loops=?,updated_at=? WHERE id=?",t.getStatus(),t.getCurrentWaypoint(),t.getWaypointElapsedMs(),t.getElapsedMs(),t.getCompletedLoops(),now(),t.getId());
        }
    }
}
