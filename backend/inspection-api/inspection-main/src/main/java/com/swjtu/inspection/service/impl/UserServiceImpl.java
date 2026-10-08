package com.swjtu.inspection.service.impl;

import cn.hutool.core.util.ObjectUtil;
import cn.hutool.core.util.StrUtil;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.toolkit.CollectionUtils;
import com.baomidou.mybatisplus.core.toolkit.Wrappers;
import com.swjtu.inspection.common.constant.UserGrade;
import com.swjtu.inspection.mapper.SysUserMapper;
import com.swjtu.inspection.po.SysUser;
import com.swjtu.inspection.service.UserService;
import com.swjtu.inspection.vo.UserVo;
import org.springframework.stereotype.Service;

import javax.annotation.Resource;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Service
public class UserServiceImpl implements UserService {

    @Resource
    SysUserMapper userMapper;

    @Override
    public UserVo login(String username, String password) {

        LambdaQueryWrapper<SysUser> queryWrapper = new LambdaQueryWrapper<>();
        queryWrapper.eq(SysUser::getUsername, username);

        SysUser sysUser = userMapper.selectOne(queryWrapper);
        if (sysUser == null||sysUser.getStatus()==0){
            return null;
        }


            return UserVo.builder()
                    .grade(sysUser.getGrade())
                    .id(sysUser.getId())
                    .password(sysUser.getPassword())
                    .status(sysUser.getStatus())
                    .username(sysUser.getUsername())
                    .build();

//        return sysUser.getPassword().equals(password);
    }

    @Override
    public Boolean checkUsername(String id, String username) {
        if (!StrUtil.isEmpty(id)){
            SysUser user = userMapper.selectById(id);
            if (user != null && StrUtil.equals(username,user.getUsername())){
                return true;
            }
        }
        int count = userMapper.selectCount(Wrappers.lambdaQuery(SysUser.class)
                .eq(SysUser::getUsername,username));
        if (count == 0){
            return true;
        }
        return false;
    }

    public static final int RootGrade = 1;

    @Override
    public Boolean checkAuthority(String userId,SysUser user) {
         SysUser op_user = userMapper.selectById(Long.parseLong(userId));
         if (ObjectUtil.isNull(op_user)){
             return false;
         }
         return op_user.getGrade()>= UserGrade.General_Admin&&op_user.getGrade()> user.getGrade();
    }

    @Override
    public Boolean deleteUser(String id) {
        return userMapper.deleteById(Long.parseLong(id)) > 0;
    }

    @Override
    public UserVo selectUser(String ID) {
        return null;
    }

    @Override
    public List<SysUser> getAllUsers() {
        return userMapper.selectList(null);
    }

    @Override
    public Boolean updateUser(SysUser user) {
        return userMapper.updateById(user)>=1;
    }

    @Override
    public Boolean addUser(SysUser user) {
        return userMapper.insert(user) > 0;
    }
//
//    @Override
//    public Boolean deleteUser(SysUser user) {
//        return userMapper.deleteById(user.getId()) > 0;
//    }


    @Override
    public Map<Integer, String> getAllUsersId() throws Exception {
        Map<Integer, String> userMap = new HashMap<>();
        List<SysUser> sysUsers = userMapper.selectList(null);
        if(CollectionUtils.isEmpty(sysUsers)){
            throw new Exception("没有用户");
        }
        for(SysUser sysUser : sysUsers){
            userMap.put(sysUser.getId().intValue(), sysUser.getUsername());
        }
        return userMap;
    }
}
