package com.swjtu.inspection.service;

import com.swjtu.inspection.vo.CrackNumVo;
import com.swjtu.inspection.vo.PageVO;

import java.util.List;

public interface CrackAlarmService {
    public PageVO getAlarm(String startTime, String endTime, Integer handle, String type, Integer page, Integer size);

    PageVO getAlarm(String startTime, String endTime, Integer handle, String type, Integer page, Integer size,
                    boolean cracksOnly);

    public boolean addAlarm(String typeCode, Double size, String picSrc, String position, Integer handle);

    boolean addAlarm(String typeCode, Double size, String picSrc, String position, Integer handle,
                     Double minWidth, Double maxWidth);

    boolean updateAlarmHandle(Integer id, Integer handle);

    List<CrackNumVo> getCountDetails();

    List<Integer> getCrackTrend();

    List<Integer> getCenterCrackNum();
}
