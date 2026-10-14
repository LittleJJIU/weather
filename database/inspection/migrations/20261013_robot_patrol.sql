-- Additive only. Apply explicitly to the inspection database; never resets business tables.
CREATE TABLE IF NOT EXISTS robot_device (
 id VARCHAR(64) PRIMARY KEY, name VARCHAR(100) NOT NULL,
 status VARCHAR(16) NOT NULL DEFAULT 'offline', location VARCHAR(200),
 created_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
);
CREATE TABLE IF NOT EXISTS robot_camera (
 id VARCHAR(64) PRIMARY KEY, robot_id VARCHAR(64) NOT NULL, name VARCHAR(100) NOT NULL,
 position VARCHAR(16) NOT NULL, source_type VARCHAR(24) NOT NULL,
 source_config TEXT NOT NULL, enabled BOOLEAN NOT NULL DEFAULT FALSE,
 unavailable_reason VARCHAR(250),
 created_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE KEY camera_position (robot_id, position),
 FOREIGN KEY (robot_id) REFERENCES robot_device(id)
);
CREATE TABLE IF NOT EXISTS patrol_route (
 id VARCHAR(64) PRIMARY KEY, robot_id VARCHAR(64) NOT NULL, name VARCHAR(100) NOT NULL,
 mode VARCHAR(16) NOT NULL, speed VARCHAR(16) NOT NULL,
 coordinate_system VARCHAR(32) NOT NULL DEFAULT 'SCHEMATIC',
 created_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 KEY robot_route (robot_id, updated_at), FOREIGN KEY (robot_id) REFERENCES robot_device(id)
);
CREATE TABLE IF NOT EXISTS patrol_waypoint (
 route_id VARCHAR(64) NOT NULL, sequence_num INT NOT NULL, id VARCHAR(64) NOT NULL,
 name VARCHAR(100) NOT NULL, x DOUBLE, y DOUBLE, action VARCHAR(24) NOT NULL,
 dwell_seconds INT NOT NULL, note VARCHAR(500),
 PRIMARY KEY (route_id, sequence_num), UNIQUE KEY waypoint_id (route_id, id),
 FOREIGN KEY (route_id) REFERENCES patrol_route(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS patrol_task (
 id VARCHAR(64) PRIMARY KEY, robot_id VARCHAR(64) NOT NULL, route_id VARCHAR(64) NOT NULL,
 execution_mode VARCHAR(24) NOT NULL, status VARCHAR(32) NOT NULL,
 route_snapshot TEXT NOT NULL, current_waypoint INT NOT NULL DEFAULT 0,
 waypoint_elapsed_ms BIGINT NOT NULL DEFAULT 0, elapsed_ms BIGINT NOT NULL DEFAULT 0,
 completed_loops INT NOT NULL DEFAULT 0, error_message VARCHAR(500),
 created_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 KEY robot_task (robot_id, created_at), FOREIGN KEY (robot_id) REFERENCES robot_device(id)
);
-- Idempotent seed: robot connectivity is NEVER inferred from demo video connectivity.
INSERT INTO robot_device (id,name,status,location)
 SELECT 'go1-01','Go1 巡检设备','offline','示意巡检区域'
 WHERE NOT EXISTS (SELECT 1 FROM robot_device WHERE id='go1-01');
INSERT INTO robot_camera (id,robot_id,name,position,source_type,source_config,enabled,unavailable_reason)
 SELECT 'go1-left','go1-01','左相机 · 演示','left','demo','{}',TRUE,NULL
 WHERE NOT EXISTS (SELECT 1 FROM robot_camera WHERE id='go1-left');
INSERT INTO robot_camera (id,robot_id,name,position,source_type,source_config,enabled,unavailable_reason)
 SELECT 'go1-right','go1-01','右相机 · 演示','right','demo','{}',TRUE,NULL
 WHERE NOT EXISTS (SELECT 1 FROM robot_camera WHERE id='go1-right');
INSERT INTO robot_camera (id,robot_id,name,position,source_type,source_config,enabled,unavailable_reason)
 SELECT 'go1-front','go1-01','前方相机','front','udp-bridge','{}',FALSE,'Nano 1 离线 / 待真机联调'
 WHERE NOT EXISTS (SELECT 1 FROM robot_camera WHERE id='go1-front');
INSERT INTO robot_camera (id,robot_id,name,position,source_type,source_config,enabled,unavailable_reason)
 SELECT 'go1-chin','go1-01','下巴相机','chin','udp-bridge','{}',FALSE,'Nano 1 离线 / 待真机联调'
 WHERE NOT EXISTS (SELECT 1 FROM robot_camera WHERE id='go1-chin');
INSERT INTO robot_camera (id,robot_id,name,position,source_type,source_config,enabled,unavailable_reason)
 SELECT 'go1-bottom','go1-01','腹部相机','bottom','udp-bridge','{}',FALSE,'Nano 3 离线 / 待修复'
 WHERE NOT EXISTS (SELECT 1 FROM robot_camera WHERE id='go1-bottom');
