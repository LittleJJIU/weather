package com.swjtu.inspection.service;

import com.baomidou.mybatisplus.core.MybatisConfiguration;
import com.baomidou.mybatisplus.extension.plugins.MybatisPlusInterceptor;
import com.baomidou.mybatisplus.extension.plugins.inner.PaginationInnerInterceptor;
import com.baomidou.mybatisplus.extension.spring.MybatisSqlSessionFactoryBean;
import com.baomidou.mybatisplus.annotation.DbType;
import com.swjtu.inspection.mapper.AlarmMapper;
import com.swjtu.inspection.service.impl.CrackAlarmServiceImpl;
import com.swjtu.inspection.vo.*;
import org.apache.ibatis.session.SqlSession;
import org.junit.jupiter.api.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.util.ReflectionTestUtils;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

/** Only an isolated in-memory H2 database; never reads deployment credentials. */
class AlarmContractTest {
    JdbcTemplate db;
    CrackAlarmServiceImpl service;
    SqlSession session;
    String start, end;
    @BeforeEach void setup() throws Exception {
        DriverManagerDataSource ds = new DriverManagerDataSource("jdbc:h2:mem:"+UUID.randomUUID()+";MODE=MySQL;DB_CLOSE_DELAY=-1", "sa", "");
        db = new JdbcTemplate(ds);
        db.execute("CREATE TABLE alarm(id INT AUTO_INCREMENT PRIMARY KEY,type_code VARCHAR(32),min_width DOUBLE,max_width DOUBLE,avg_width_px DOUBLE,location_desc VARCHAR(128),distance_m DOUBLE,pic_src VARCHAR(255),handle INT,create_time TIMESTAMP)");
        MybatisConfiguration configuration = new MybatisConfiguration();
        configuration.addMapper(AlarmMapper.class);
        MybatisPlusInterceptor plugins = new MybatisPlusInterceptor();
        plugins.addInnerInterceptor(new PaginationInnerInterceptor(DbType.H2));
        MybatisSqlSessionFactoryBean factory = new MybatisSqlSessionFactoryBean();
        factory.setDataSource(ds); factory.setConfiguration(configuration); factory.setPlugins(plugins);
        session = factory.getObject().openSession(true);
        service = new CrackAlarmServiceImpl();
        ReflectionTestUtils.setField(service, "alarmMapper", session.getMapper(AlarmMapper.class));
        DateTimeFormatter format = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");
        start = LocalDateTime.now().minusDays(7).format(format);
        end = LocalDateTime.now().plusSeconds(5).format(format);
    }
    @AfterEach void close() { if(session!=null) session.close(); }
    void seed() {
        String[] types={"NORMAL","普通裂缝","NORMAL","普通裂缝","DANGER","危险裂缝","DANGER","NORMAL"};
        for(int i=0;i<types.length;i++) db.update("INSERT INTO alarm(type_code,handle,create_time) VALUES(?,?,?)",
                types[i],0,LocalDateTime.now().toLocalDate().atStartOfDay());
    }
    PageVO query(String type, int limit) { return service.getAlarm(start,end,null,type,1,limit,true); }
    @Test void mixedAndMigratedTypesHaveIdenticalFilteredTotals() {
        seed();
        assertEquals(8L,query(null,5).getTotal());
        assertEquals(3L,query("DANGER",1).getTotal());
        assertEquals(3L,query("危险裂缝",5).getTotal());
        assertEquals(5L,query("NORMAL",5).getTotal());
        List<CrackAlarmVo> records=(List<CrackAlarmVo>)query("DANGER",1).getRecords();
        assertEquals(1,records.size()); assertEquals("DANGER",records.get(0).getTypeCode());
        assertEquals("危险裂缝",records.get(0).getType());
        db.update("UPDATE alarm SET type_code='DANGER' WHERE type_code='危险裂缝'");
        db.update("UPDATE alarm SET type_code='NORMAL' WHERE type_code='普通裂缝'");
        assertEquals(8L,query(null,5).getTotal()); assertEquals(3L,query("DANGER",1).getTotal());
        assertEquals(5L,query("普通裂缝",5).getTotal());
        assertEquals(8,db.queryForObject("SELECT COUNT(*) FROM alarm",Integer.class));
        assertEquals(Arrays.asList(8,8),service.getCenterCrackNum());
        assertEquals(8,service.getCrackTrend().stream().mapToInt(Integer::intValue).sum());
        assertEquals("3",service.getCountDetails().get(2).getTodayNum());
    }
    @Test void newWritesUseCodesAndExplicitMeasurementAndLocationFields() {
        assertTrue(service.addAlarm("普通裂缝","image.png",0,0.8,3.2,null,"巡检点B-桥面中央",null));
        assertTrue(service.addAlarm("DANGER","video.mp4",0,0.8,4.6,2.5,null,12.5));
        List<CrackAlarmVo> records=(List<CrackAlarmVo>)query(null,5).getRecords();
        CrackAlarmVo image=records.stream().filter(v->"NORMAL".equals(v.getTypeCode())).findFirst().get();
        CrackAlarmVo video=records.stream().filter(v->"DANGER".equals(v.getTypeCode())).findFirst().get();
        assertEquals("普通裂缝",image.getType()); assertEquals(3.2,image.getMaxWidth());
        assertNull(image.getAvgWidthPx()); assertEquals("px",image.getWidthUnit());
        assertEquals("巡检点B-桥面中央",image.getLocationDesc());
        assertNull(image.getDistanceM()); assertEquals(2.5,video.getAvgWidthPx());
        assertEquals(4.6,video.getMaxWidth()); assertEquals(12.5,video.getDistanceM());
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME='ALARM' AND COLUMN_NAME IN ('SIZE','POSITION')",Integer.class));
        assertFalse(new com.fasterxml.jackson.databind.ObjectMapper().valueToTree(image).has("size"));
        assertFalse(new com.fasterxml.jackson.databind.ObjectMapper().valueToTree(image).has("position"));
    }
    @Test void absentMeasurementsAndLocationRemainUnknownWithoutRetiredColumns() {
        service.addAlarm("危险裂缝","unknown.mp4",0,null,null,null,null,null);
        CrackAlarmVo unknown=((List<CrackAlarmVo>)query(null,5).getRecords()).get(0);
        assertNull(unknown.getAvgWidthPx()); assertNull(unknown.getMaxWidth()); assertNull(unknown.getWidthUnit());
        assertNull(unknown.getDistanceM()); assertNull(unknown.getLocationDesc());
        assertThrows(IllegalArgumentException.class,()->service.addAlarm("UNKNOWN","x",0,null,null,null,null,null));
        assertEquals(1L,query(null,5).getTotal());
    }
}
