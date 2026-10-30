package com.swjtu.inspection.domain;

import java.util.*;

/** Stable wire/storage codes; thresholds remain owned by crack_type. */
public enum AlarmType {
    NONE("无裂缝"), NORMAL("普通裂缝"), DANGER("危险裂缝");
    private final String displayName;
    AlarmType(String displayName) { this.displayName = displayName; }
    public String displayName() { return displayName; }
    public List<String> storageValues() { return Arrays.asList(name(), displayName); }
    public static AlarmType from(String value) {
        for (AlarmType type : values()) {
            if (type.name().equals(value) || type.displayName.equals(value)) return type;
        }
        throw new IllegalArgumentException("未知裂缝类型，不能自动映射为无裂缝");
    }
    public static List<String> crackStorageValues() {
        List<String> values = new ArrayList<>(NORMAL.storageValues());
        values.addAll(DANGER.storageValues());
        return values;
    }
}
