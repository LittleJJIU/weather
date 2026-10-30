package com.swjtu.inspection.domain;

/** Validation of explicit px measurements and location values; no inferred units. */
public final class AlarmMetadata {
    private AlarmMetadata() {}
    /** Old HTTP position is accepted only as literal text, never inferred as metres. */
    public static String location(String locationDesc, String legacyPosition) {
        String value = locationDesc != null ? locationDesc : legacyPosition;
        return value == null || value.isEmpty() ? null : value;
    }
    public static void validate(String locationDesc, Double distanceM, Double... widths) {
        if ((locationDesc != null && locationDesc.length() > 128)
                || (distanceM != null && (!Double.isFinite(distanceM) || distanceM < 0))) {
            throw new IllegalArgumentException("位置描述过长或距起点米数无效");
        }
        for (Double width : widths) {
            if (width != null && (!Double.isFinite(width) || width < 0))
                throw new IllegalArgumentException("裂缝宽度必须是有效的非负 px 数值");
        }
    }

}
