package com.swjtu.inspection.service.impl;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.swjtu.inspection.mapper.AlarmMapper;
import com.swjtu.inspection.mapper.CrackTypeMapper;
import com.swjtu.inspection.po.Alarm;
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
            queryWrapper.in(Alarm::getTypeCode, Arrays.asList("普通裂缝", "危险裂缝"));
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
            queryWrapper.eq(Alarm::getTypeCode, type);
        }

        // 按创建时间降序排序
        queryWrapper.orderByDesc(Alarm::getCreateTime);

        Page page1 = new Page(page, size);
        IPage<Alarm> alarmIPage = alarmMapper.selectPage(page1, queryWrapper);
        List<Alarm> records = alarmIPage.getRecords();


        List<CrackAlarmVo> collect = records.stream().map(v -> {
            String pos = "";
            if (v.getPosition() == null || v.getPosition().equals("")) {
                pos = "未添加";
            } else {
                pos = v.getPosition() + "米";
            }
            return CrackAlarmVo.builder()
                    .id(v.getId())
                    .createTime(v.getCreateTime().format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")))
                    .handle(v.getHandle())
                    .picSrc(v.getPicSrc())
                    .mediaType(v.getPicSrc() != null && v.getPicSrc().toLowerCase(Locale.ROOT).endsWith(".mp4")
                            ? "video" : "image")
                    .position(pos)
                    .size(v.getSize())
                    .minWidth(v.getMinWidth())
                    .maxWidth(v.getMaxWidth())
                    .type(v.getTypeCode())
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
    public boolean addAlarm(String typeCode, Double size, String picSrc, String position, Integer handle) {
        return addAlarm(typeCode, size, picSrc, position, handle, null, null);
    }

    @Override
    public boolean addAlarm(String typeCode, Double size, String picSrc, String position, Integer handle,
                            Double minWidth, Double maxWidth) {
        Alarm alarm = Alarm.builder()
                .typeCode(typeCode)
                .size(size)
                .minWidth(minWidth)
                .maxWidth(maxWidth)
                .picSrc(picSrc)
                .position(position)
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
        String[] crackTypes = {"无裂缝", "普通裂缝", "危险裂缝"};

        for (String type : crackTypes) {
            LambdaQueryWrapper<Alarm> todayWrapper = new LambdaQueryWrapper<>();
            todayWrapper.eq(Alarm::getTypeCode, type).ge(Alarm::getCreateTime, todayStart);
            long todayNum = alarmMapper.selectCount(todayWrapper);

            LambdaQueryWrapper<Alarm> weekWrapper = new LambdaQueryWrapper<>();
            weekWrapper.eq(Alarm::getTypeCode, type).ge(Alarm::getCreateTime, weekStart);
            long weekNum = alarmMapper.selectCount(weekWrapper);

            LambdaQueryWrapper<Alarm> monthWrapper = new LambdaQueryWrapper<>();
            monthWrapper.eq(Alarm::getTypeCode, type).ge(Alarm::getCreateTime, monthStart);
            long monthNum = alarmMapper.selectCount(monthWrapper);

            // 添加到结果列表
            res.add(new CrackNumVo(type, String.valueOf(todayNum), String.valueOf(weekNum), String.valueOf(monthNum)));
        }

        return res;

    }

    @Override
    public List<Integer> getCrackTrend() {
        List<Integer> crackTrend = new ArrayList<>();
        LocalDateTime now = LocalDateTime.now();
        // 裂缝类型
        List<String> crackTypes = Arrays.asList("普通裂缝", "危险裂缝");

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
        queryWrapper.in(Alarm::getTypeCode, Arrays.asList("普通裂缝", "危险裂缝"))
                .ge(Alarm::getCreateTime, todayStart);

        int count = alarmMapper.selectCount(queryWrapper);
        num.add(count);


        // 统计当天的裂缝数量
        LambdaQueryWrapper<Alarm> queryWrapperAll = new LambdaQueryWrapper<>();
        queryWrapperAll.in(Alarm::getTypeCode, Arrays.asList("普通裂缝", "危险裂缝"));

        int count2 = alarmMapper.selectCount(queryWrapperAll);
        num.add(count2);


        return num;
    }

}
