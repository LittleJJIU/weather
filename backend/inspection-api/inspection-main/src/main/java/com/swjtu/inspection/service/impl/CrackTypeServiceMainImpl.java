package com.swjtu.inspection.service.impl;


import com.baomidou.mybatisplus.core.toolkit.Wrappers;
import com.swjtu.inspection.mapper.CrackTypeMapper;
import com.swjtu.inspection.po.CrackType;
import com.swjtu.inspection.service.CrackTypeService;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.util.List;

@Service
@Slf4j
public class CrackTypeServiceMainImpl implements CrackTypeService {

    @Resource
    CrackTypeMapper crackTypeMapper;

    @Override
    public List<CrackType> getCrackType() {
        List<CrackType> crackTypes = crackTypeMapper.selectList(null);
        return crackTypes;
    }
}
