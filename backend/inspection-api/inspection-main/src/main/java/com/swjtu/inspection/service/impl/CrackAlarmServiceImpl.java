package com.swjtu.inspection.service.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.swjtu.inspection.mapper.AlarmMapper;
import com.swjtu.inspection.mapper.CrackTypeMapper;
import com.swjtu.inspection.po.Alarm;
import com.swjtu.inspection.domain.AlarmType;
import com.swjtu.inspection.domain.AlarmMetadata;
import com.swjtu.inspection.po.CrackType;
import com.swjtu.inspection.service.CrackAlarmService;
import com.swjtu.inspection.vo.CrackAlarmVo;
import com.swjtu.inspection.vo.CrackNumVo;
import com.swjtu.inspection.vo.PageVO;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.time.DayOfWeek;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.time.temporal.TemporalAdjusters;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.stream.Collectors;

@Service
public class CrackAlarmServiceImpl implements CrackAlarmService {

    @Resource
    AlarmMapper alarmMapper;
    @Resource
    CrackTypeMapper crackTypeMapper;

    @Override
    public PageVO getAlarm(String startTime, String endTime, Integer handle, String type, Integer page, Integer size) {
        return getAlarm(startTime, endTime, handle, type, page, size, false);
    }

    @Override
    public PageVO getAlarm(String startTime, String endTime, Integer handle, String type, Integer page, Integer size,
                           boolean cracksOnly) {

        page = Optional.ofNullable(page).orElse(1);
        size = Optional.ofNullable(size).orElse(10);

        LambdaQueryWrapper<Alarm> queryWrapper = new LambdaQueryWrapper<>();
        if (cracksOnly) {
            queryWrapper.in(Alarm::getTypeCode, AlarmType.crackStorageValues());
        }
        DateTimeFormatter df = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

        // 添加时间范围条件
        if (startTime != null && !startTime.trim().isEmpty()) {
            LocalDateTime startDateTime = LocalDateTime.parse(startTime, df);
            queryWrapper.ge(Alarm::getCreateTime, startDateTime);
        }
        if (endTime != null && !endTime.trim().isEmpty()) {
            LocalDateTime endDateTime = LocalDateTime.parse(endTime, df);
            queryWrapper.le(Alarm::getCreateTime, endDateTime);
        }

        // 处理状态条件 (假设handle的默认值是 -1，表示不过滤)
        if (handle != null && handle != -1) {
            queryWrapper.eq(Alarm::getHandle, handle);
        }

        // 类型条件 (假设type的默认值是 -1，表示不过滤)
        if (type != null && !type.equals("")) {
            queryWrapper.in(Alarm::getTypeCode, AlarmType.from(type).storageValues());
        }

        // 按创建时间降序排序
        queryWrapper.orderByDesc(Alarm::getCreateTime);

        Page page1 = new Page(page, size);
        IPage<Alarm> alarmIPage = alarmMapper.selectPage(page1, queryWrapper);
        List<Alarm> records = alarmIPage.getRecords();


        List<CrackAlarmVo> collect = records.stream().map(v -> {
            AlarmType canonical = null;
            try { canonical = AlarmType.from(v.getTypeCode()); } catch (IllegalArgumentException ignored) {}
            return CrackAlarmVo.builder()
                    .id(v.getId())
                    .createTime(v.getCreateTime().format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")))
                    .handle(v.getHandle())
                    .picSrc(v.getPicSrc())
                    .mediaType(v.getPicSrc() != null && v.getPicSrc().toLowerCase(Locale.ROOT).endsWith(".mp4")
                            ? "video" : "image")
                    .locationDesc(v.getLocationDesc())
                    .distanceM(v.getDistanceM())
                    .avgWidthPx(v.getAvgWidthPx())
                    .widthUnit(v.getMinWidth() != null || v.getMaxWidth() != null || v.getAvgWidthPx() != null ? "px" : null)
                    .minWidth(v.getMinWidth())
                    .maxWidth(v.getMaxWidth())
                    .type(canonical == null ? v.getTypeCode() : canonical.displayName())
                    .typeCode(canonical == null ? v.getTypeCode() : canonical.name())
                    .build();
        }).collect(Collectors.toList());


        PageVO build = PageVO.builder()
                .current(alarmIPage.getCurrent())
                .size(alarmIPage.getSize())
                .total(alarmIPage.getTotal())
                .records(collect)
                .pages(alarmIPage.getPages())
                .build();

        return build;
    }

    @Override
    public boolean addAlarm(String typeCode, String picSrc, Integer handle, Double minWidth, Double maxWidth,
                            Double avgWidthPx, String locationDesc, Double distanceM) {
        AlarmMetadata.validate(locationDesc, distanceM, minWidth, maxWidth, avgWidthPx);
        if ((minWidth != null && maxWidth != null && minWidth > maxWidth)
                || (avgWidthPx != null && minWidth != null && avgWidthPx < minWidth)
                || (avgWidthPx != null && maxWidth != null && avgWidthPx > maxWidth))
            throw new IllegalArgumentException("最小、最大、平均宽度范围冲突");
        Alarm alarm = Alarm.builder()
                .typeCode(AlarmType.from(typeCode).name())
                .avgWidthPx(avgWidthPx).locationDesc(locationDesc).distanceM(distanceM)
                .minWidth(minWidth)
                .maxWidth(maxWidth)
                .picSrc(picSrc)
                .handle(handle)
                .createTime(LocalDateTime.now())
                .build();
        int insert = alarmMapper.insert(alarm);
        return insert > 0;
    }

    @Override
    public boolean updateAlarmHandle(Integer id, Integer handle) {
        LambdaUpdateWrapper<Alarm> updateWrapper = new LambdaUpdateWrapper<>();
        updateWrapper.eq(Alarm::getId, id).set(Alarm::getHandle, handle);
        return alarmMapper.update(null, updateWrapper) > 0;
    }

    @Override
    public List<CrackNumVo> getCountDetails() {
        List<CrackNumVo> res = new ArrayList<>();
        LocalDateTime now = LocalDateTime.now();
        LocalDateTime todayStart = now.toLocalDate().atStartOfDay();
        LocalDateTime weekStart = now.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY)).toLocalDate().atStartOfDay();
        LocalDateTime monthStart = now.with(TemporalAdjusters.firstDayOfMonth()).toLocalDate().atStartOfDay();

        // 裂缝类型
        AlarmType[] crackTypes = AlarmType.values();

        for (AlarmType type : crackTypes) {
            LambdaQueryWrapper<Alarm> todayWrapper = new LambdaQueryWrapper<>();
            todayWrapper.in(Alarm::getTypeCode, type.storageValues()).ge(Alarm::getCreateTime, todayStart);
            long todayNum = alarmMapper.selectCount(todayWrapper);

            LambdaQueryWrapper<Alarm> weekWrapper = new LambdaQueryWrapper<>();
            weekWrapper.in(Alarm::getTypeCode, type.storageValues()).ge(Alarm::getCreateTime, weekStart);
            long weekNum = alarmMapper.selectCount(weekWrapper);

            LambdaQueryWrapper<Alarm> monthWrapper = new LambdaQueryWrapper<>();
            monthWrapper.in(Alarm::getTypeCode, type.storageValues()).ge(Alarm::getCreateTime, monthStart);
            long monthNum = alarmMapper.selectCount(monthWrapper);

            // 添加到结果列表
            res.add(new CrackNumVo(type.displayName(), String.valueOf(todayNum), String.valueOf(weekNum), String.valueOf(monthNum)));
        }

        return res;

    }

    @Override
    public List<Integer> getCrackTrend() {
        List<Integer> crackTrend = new ArrayList<>();
        LocalDateTime now = LocalDateTime.now();
        // 裂缝类型
        List<String> crackTypes = AlarmType.crackStorageValues();

        // 计算过去 7 天的起始时间
        for (int i = 6; i >= 0; i--) {
            LocalDateTime dayStart = now.minusDays(i).toLocalDate().atStartOfDay();
            LocalDateTime dayEnd = dayStart.plusDays(1); // 当天结束时间

            // 统计当天的裂缝数量
            LambdaQueryWrapper<Alarm> queryWrapper = new LambdaQueryWrapper<>();
            queryWrapper.in(Alarm::getTypeCode, crackTypes).ge(Alarm::getCreateTime, dayStart)
                    .lt(Alarm::getCreateTime, dayEnd);

            int count = alarmMapper.selectCount(queryWrapper);
            crackTrend.add(count);
        }

        return crackTrend;
    }

    @Override
    public List<Integer> getCenterCrackNum() {
        List<Integer> num = new ArrayList<>();
        LocalDateTime now = LocalDateTime.now();

        LocalDateTime todayStart = now.toLocalDate().atStartOfDay();

        // 统计当天的裂缝数量
        LambdaQueryWrapper<Alarm> queryWrapper = new LambdaQueryWrapper<>();
        queryWrapper.in(Alarm::getTypeCode, AlarmType.crackStorageValues())
                .ge(Alarm::getCreateTime, todayStart);

        int count = alarmMapper.selectCount(queryWrapper);
        num.add(count);


        // 统计当天的裂缝数量
        LambdaQueryWrapper<Alarm> queryWrapperAll = new LambdaQueryWrapper<>();
        queryWrapperAll.in(Alarm::getTypeCode, AlarmType.crackStorageValues());

        int count2 = alarmMapper.selectCount(queryWrapperAll);
        num.add(count2);


        return num;
    }

}
