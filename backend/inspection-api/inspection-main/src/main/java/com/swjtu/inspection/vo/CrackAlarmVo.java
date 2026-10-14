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
    String mediaType;
    String type;
    Double size;
    Double minWidth;
    Double maxWidth;
    String position;
    String createTime;
    Integer handle;
}
