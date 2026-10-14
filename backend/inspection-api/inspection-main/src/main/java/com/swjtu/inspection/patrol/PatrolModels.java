package com.swjtu.inspection.patrol;

import lombok.Data;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

public final class PatrolModels {
    private PatrolModels() {}
    @Data public static class Waypoint {
        private String id, name, action, note;
        private Double x, y;
        private int dwellSeconds;
    }
    @Data public static class Route {
        private String id, robotId, name, mode, speed, updatedAt;
        private String coordinateSystem = "SCHEMATIC";
        private List<Waypoint> waypoints = new ArrayList<>();
    }
    @Data public static class Task {
        private String id, robotId, routeId, status, createdAt, updatedAt, errorMessage;
        private String executionMode = "SIMULATION";
        private Route route;
        private int currentWaypoint, completedLoops;
        private long waypointElapsedMs, elapsedMs;
        private double progress;
    }
    @Data public static class Camera {
        private String id, robotId, name, position, sourceType, unavailableReason;
        private boolean enabled;
        // Accepted only on configuration writes / service-token-only reads.
        private Map<String, Object> sourceConfig;
    }
}
