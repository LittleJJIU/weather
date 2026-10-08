package com.swjtu.inspection.vo;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@AllArgsConstructor
@NoArgsConstructor
@Builder
public class CrackAlarmVo {
    Integer id;
    String picSrc;
    String type;
    Double size;
    String position;
    String createTime;
    Integer handle;
}
