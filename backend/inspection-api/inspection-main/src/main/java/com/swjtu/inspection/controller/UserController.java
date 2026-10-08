package com.swjtu.inspection.controller;


import cn.hutool.core.util.StrUtil;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.toolkit.Wrappers;
import com.swjtu.inspection.common.enums.MessageEnum;
import com.swjtu.inspection.common.vo.ResultVO;
import com.swjtu.inspection.mapper.SysUserMapper;
import com.swjtu.inspection.po.SysUser;
import com.swjtu.inspection.service.UserService;
import com.swjtu.inspection.vo.UserVo;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import io.swagger.annotations.ApiResponse;
import io.swagger.annotations.ApiResponses;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import javax.annotation.Resource;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("api/user")
@Slf4j
@Api(tags = "系统用户控制器")
public class UserController {

    @Resource
    private UserService userService;
    @Resource
    private SysUserMapper userMapper;

    @PostMapping("login")
    @ApiOperation(value = "用户登录")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO login(String username, String password){
        log.info("username:"+username);
        UserVo userVo = userService.login(username, password);
        if(userVo == null){
            return ResultVO.error(MessageEnum.EM4_NO_THIS_USER);
        }
        if(StrUtil.equals(userVo.getPassword(),password)){
            return ResultVO.success(MessageEnum.MSG_OK,userVo);
        }else {
            return ResultVO.error(MessageEnum.EM4_USER_PWD_ERROR);
        }

    }
    @GetMapping("getUsers")
    @ApiOperation(value = "用户信息全量获取")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO getUsers(){
        List<SysUser> userList = userService.getAllUsers();
        return ResultVO.success(MessageEnum.MSG_OK,userList);
    }

    @PostMapping("updateUser")
    @ApiOperation(value = "用户信息跟新")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO updateUser(String dataId,SysUser user,String userId){
        SysUser user1 = userMapper.selectById(dataId);
        if (user1==null)
            return ResultVO.error("修改用户不存在");
        if (dataId.equals(userId)){ //能修改自己的信息
            user.setId(Long.parseLong(dataId));
            Boolean ret = userService.updateUser(user);
            if (ret)
                return ResultVO.success(MessageEnum.MSG_OK);
            else  return ResultVO.error(MessageEnum.MSG_ERR);
        }
        if (!userService.checkAuthority(userId,user1)){
            return ResultVO.error(MessageEnum.NOT_PERMISSION);
        }
        if(!userService.checkUsername(dataId,user.getUsername())){
            return ResultVO.error(MessageEnum.EM4_USER_ALREADY_REG);
        }
        user.setId(Long.parseLong(dataId));
        Boolean ret = userService.updateUser(user);
        if (ret)
            return ResultVO.success(MessageEnum.MSG_OK);
        return ResultVO.error(MessageEnum.MSG_ERR);
    }



    @PostMapping("addUser")
    @ApiOperation(value = "用户增加")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO addUser(SysUser user,String userId){
        if (!userService.checkAuthority(userId,user)){
            return ResultVO.error(MessageEnum.NOT_PERMISSION);
        }
        if(!userService.checkUsername("",user.getUsername())){
            return ResultVO.error(MessageEnum.EM4_USER_ALREADY_REG);
        }

        Boolean ret = userService.addUser(user);
        if (ret)
            return ResultVO.success(MessageEnum.MSG_OK);
        return ResultVO.error(MessageEnum.MSG_ERR);
    }
    @PostMapping("delUser")
    @ApiOperation(value = "用户删除")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO delUser(String dataId,String userId){
        SysUser user = userMapper.selectById(Long.parseLong(dataId));
        if (user==null||user.getGrade()==null)
            return ResultVO.error("用户信息不完整，请重试");
        if (!userService.checkAuthority(userId,user)){
            return ResultVO.error(MessageEnum.NOT_PERMISSION);
        }
        Boolean ret = userService.deleteUser(dataId);
        if (ret)
            return ResultVO.success(MessageEnum.MSG_OK);
        return ResultVO.error(MessageEnum.MSG_ERR);
    }


    @GetMapping("getUsersId")
    @ApiOperation(value = "获取用户信息id和name键值对")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO getUsersId(){
        Map<Integer, String> usersId = null;
        try {
            usersId = userService.getAllUsersId();
        } catch (Exception e) {
            e.printStackTrace();
            return ResultVO.error(MessageEnum.EM4_NO_THIS_USER, "用户列表为空");
        }
        return ResultVO.success(MessageEnum.MSG_OK,usersId);
    }
    @PostMapping("permissionVerification")
    @ApiOperation(value = "用户权限验证")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO permissionVerification(String username, String password){
        SysUser user = userMapper.selectOne(Wrappers.lambdaQuery(SysUser.class).eq(SysUser::getUsername, username));

        if (user == null) {
            return ResultVO.error(MessageEnum.EM3_QUERY_ERROR, "未知用户");
        }
        if (user.getGrade() < 1)
            return ResultVO.error("当前用户无操作权限");
        if(!user.getPassword().equals(password))
            return ResultVO.error("请输入正确密码");
        return ResultVO.success(MessageEnum.MSG_OK);
    }
}
