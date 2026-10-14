package com.swjtu.inspection.patrol;

import com.swjtu.inspection.common.vo.ResultVO;
import com.swjtu.inspection.common.enums.MessageEnum;
import org.springframework.web.bind.annotation.*;
import org.springframework.scheduling.annotation.EnableScheduling;
import java.util.*;
import static com.swjtu.inspection.patrol.PatrolModels.*;

@RestController
@EnableScheduling
@RequestMapping("/api/robots")
public class PatrolController {
    private final PatrolService service;
    public PatrolController(PatrolService service) { this.service=service; }
    private ResultVO ok(Object v) { return ResultVO.success(MessageEnum.MSG_OK,v); }
    @GetMapping public ResultVO robots() { return ok(service.robots()); }
    @GetMapping("/video-sources") public ResultVO videoSources() { return ok(service.cameras(null,true)); }
    @GetMapping("/{robot}/cameras") public ResultVO cameras(@PathVariable String robot) { return ok(service.cameras(robot,false)); }
    @PutMapping("/{robot}/cameras/{id}") public ResultVO camera(@PathVariable String robot,@PathVariable String id,@RequestBody Camera c) {
        service.saveCamera(robot,id,c); return cameras(robot);
    }
    @GetMapping("/{robot}/patrol-route") public ResultVO latest(@PathVariable String robot) {
        List<Route> rs=service.routes(robot); return ok(rs.isEmpty()?null:rs.get(0));
    }
    @PutMapping("/{robot}/patrol-route") public ResultVO save(@PathVariable String robot,@RequestBody Route r) { return ok(service.saveRoute(robot,r)); }
    @GetMapping("/{robot}/patrol-routes") public ResultVO routes(@PathVariable String robot) { return ok(service.routes(robot)); }
    @GetMapping("/{robot}/patrol-routes/{id}") public ResultVO route(@PathVariable String robot,@PathVariable String id) { return ok(service.route(robot,id)); }
    @DeleteMapping("/{robot}/patrol-routes/{id}") public ResultVO delete(@PathVariable String robot,@PathVariable String id) { service.deleteRoute(robot,id); return ok(true); }
    @PostMapping("/{robot}/patrol/dispatch") public ResultVO dispatch(@PathVariable String robot) {
        service.requireRobot(robot);
        Map<String,Object> r=new LinkedHashMap<>(); r.put("accepted",false); r.put("executionMode","REAL_DISABLED");
        r.put("message","真实控制未启用；当前路线仅使用示意坐标，请使用模拟巡检"); return ok(r);
    }
    @PostMapping("/{robot}/patrol/simulate") public ResultVO simulate(@PathVariable String robot,@RequestBody Map<String,String> req) { return ok(service.simulate(robot,req.get("routeId"))); }
    @GetMapping("/{robot}/patrol/tasks") public ResultVO tasks(@PathVariable String robot) { return ok(service.tasks(robot)); }
    @GetMapping("/{robot}/patrol/tasks/{id}") public ResultVO task(@PathVariable String robot,@PathVariable String id) { return ok(service.task(robot,id)); }
    @PostMapping("/{robot}/patrol/tasks/{id}/{action}") public ResultVO control(@PathVariable String robot,@PathVariable String id,@PathVariable String action) { return ok(service.control(robot,id,action)); }
    @ExceptionHandler(IllegalArgumentException.class) public ResultVO invalid(IllegalArgumentException e) { return ResultVO.error(e.getMessage()); }
    @ExceptionHandler(org.springframework.dao.DataAccessException.class) public ResultVO unavailable(org.springframework.dao.DataAccessException e) {
        return ResultVO.error("巡检数据库不可用或增量 migration 尚未应用；请查看服务日志");
    }
}
