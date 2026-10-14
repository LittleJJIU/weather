package com.swjtu.inspection.patrol;

public final class MockMotionAdapter implements MotionAdapter {
    public String executionMode() { return "SIMULATION"; }
    public void visit(PatrolModels.Waypoint waypoint) { /* No I/O, no SDK, no movement. */ }
}
