package com.swjtu.inspection.patrol;

/** Deliberately not registered as a Spring bean. Never imports or invokes Go1 SDK. */
public final class FutureGo1MotionAdapter implements MotionAdapter {
    public String executionMode() { return "REAL_DISABLED"; }
    public void visit(PatrolModels.Waypoint waypoint) {
        throw new UnsupportedOperationException("真实控制未启用；示意坐标不具备导航语义");
    }
}
