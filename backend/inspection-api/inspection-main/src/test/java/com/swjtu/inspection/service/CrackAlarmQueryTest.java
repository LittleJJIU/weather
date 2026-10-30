package com.swjtu.inspection.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.TableInfoHelper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.swjtu.inspection.mapper.AlarmMapper;
import com.swjtu.inspection.po.Alarm;
import com.swjtu.inspection.service.impl.CrackAlarmServiceImpl;
import com.swjtu.inspection.vo.PageVO;
import org.apache.ibatis.builder.MapperBuilderAssistant;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.Collections;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class CrackAlarmQueryTest {
    @Test void bothCrackTypesAndTimeBoundsFilterCountAndRecordsInSameSelect() {
        TableInfoHelper.initTableInfo(new MapperBuilderAssistant(new MybatisConfiguration(), ""), Alarm.class);
        AlarmMapper mapper = mock(AlarmMapper.class);
        when(mapper.selectPage(any(Page.class), any())).thenAnswer(invocation -> {
            Page<Alarm> page = invocation.getArgument(0);
            page.setTotal(27L);
            page.setRecords(Collections.emptyList());
            return page;
        });
        CrackAlarmServiceImpl service = new CrackAlarmServiceImpl();
        ReflectionTestUtils.setField(service, "alarmMapper", mapper);
        PageVO result = service.getAlarm("2026-10-23 12:30:00", "2026-10-30 12:30:00", null, null, 1, 5, true);
        ArgumentCaptor<LambdaQueryWrapper> query = ArgumentCaptor.forClass(LambdaQueryWrapper.class);
        verify(mapper).selectPage(any(Page.class), query.capture());
        String sql = query.getValue().getSqlSegment();
        assertTrue(sql.contains("type_code IN"));
        assertTrue(sql.contains("create_time >="));
        assertTrue(sql.contains("create_time <="));
        assertTrue(query.getValue().getParamNameValuePairs().containsValue("普通裂缝"));
        assertTrue(query.getValue().getParamNameValuePairs().containsValue("危险裂缝"));
        assertEquals(27L, result.getTotal());
    }
}
