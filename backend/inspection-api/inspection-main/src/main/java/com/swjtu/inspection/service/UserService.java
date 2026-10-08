package com.swjtu.inspection.service;

import com.swjtu.inspection.po.SysUser;
import com.swjtu.inspection.vo.UserVo;

import java.util.List;
import java.util.Map;

public interface UserService {
    // 用户登录
    UserVo login(String username, String password);

    // 新增用户

    Boolean checkUsername(String s, String username);

    Boolean checkAuthority(String userId,SysUser user);


    // 删除用户
    Boolean deleteUser(String id);

    // 更新用户信息


    // 查询用户信息
    UserVo selectUser(String ID);

    List<SysUser> getAllUsers();

    Boolean updateUser(SysUser user);

    Boolean addUser(SysUser user);

    Map<Integer, String> getAllUsersId() throws Exception;//获取用户id和name

}
