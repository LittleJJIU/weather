package com.swjtu.inspection.vo;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@AllArgsConstructor
@NoArgsConstructor
@Builder
public class CrackNumVo {
    String eventName;
    String todayNum;
    String weekNum;
    String monthNum;
}
