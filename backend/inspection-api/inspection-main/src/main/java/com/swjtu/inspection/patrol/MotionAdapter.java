package com.swjtu.inspection.patrol;

/** Future integration boundary. SCHEMATIC coordinates cannot be used for real navigation. */
public interface MotionAdapter {
    String executionMode();
    void visit(PatrolModels.Waypoint waypoint);
}
