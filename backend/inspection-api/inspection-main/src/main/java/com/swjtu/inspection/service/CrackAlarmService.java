package com.swjtu.inspection.service;

import com.swjtu.inspection.vo.CrackNumVo;
import com.swjtu.inspection.vo.PageVO;

import java.util.List;

public interface CrackAlarmService {
    public PageVO getAlarm(String startTime, String endTime, Integer handle, String type, Integer page, Integer size);

    PageVO getAlarm(String startTime, String endTime, Integer handle, String type, Integer page, Integer size,
                    boolean cracksOnly);

    boolean addAlarm(String typeCode, String picSrc, Integer handle, Double minWidth, Double maxWidth,
                     Double avgWidthPx, String locationDesc, Double distanceM);

    boolean updateAlarmHandle(Integer id, Integer handle);

    List<CrackNumVo> getCountDetails();

    List<Integer> getCrackTrend();

    List<Integer> getCenterCrackNum();
}
