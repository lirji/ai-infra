import React, {useEffect,useState} from "react";
import axios from "axios";
import {Alert,Button,Space,Spin} from "antd";


export const http = axios.create({ timeout: 6000, headers: { "X-Nexus": "console" } });
export const brand = (
  <div className="brand">
    <svg width="34" height="34" viewBox="0 0 36 36" aria-hidden="true">
      <path fill="currentColor" d="M2 31V5h8l16 18V5h8v26h-8L10 13v18z"/>
      <path fill="#17ba91" d="M10 13v10l-8 8V5zM26 23V13l8-8v26z"/>
    </svg>
    NexusAI
  </div>
);
// 网络中断或组件下载异常时，始终提供可操作的返回路径。
export function LoadingPage({label,logout}:{label:string;logout:()=>void}){
  const [slow,setSlow]=useState(false)
  useEffect(()=>{
    const timer=window.setTimeout(()=>setSlow(true),3000)
    return ()=>clearTimeout(timer)
  },[])
  return <main className="center"><Space direction="vertical" align="center" size="middle" role="status">
    {slow?<Alert type="warning" message={label+"耗时较长"} description="服务响应较慢，可继续等待或重新加载。"/>:<><Spin/> {label}…</>}
    {slow&&<Space><Button type="primary" onClick={()=>location.reload()}>重新加载</Button><Button onClick={logout}>退出登录</Button></Space>}
  </Space></main>
}

/** 查询错误只展示固定文案和合法等待秒数，不转发内部响应文本。 */
export function readFailure(error:unknown){
  const response=axios.isAxiosError(error)?error.response:undefined
  if(response?.status===401)return "登录已失效，请重新登录。"
  if(response?.status===403)return "当前账号没有查看权限，请切换项目或联系管理员。"
  if(response?.status===429){
    const delay=Number(response.headers["retry-after"])
    return Number.isSafeInteger(delay)&&delay>0&&delay<=86400
      ? "请求过于频繁，请在 "+delay+" 秒后重试。" : "请求过于频繁，请稍后重试。"
  }
  return navigator.onLine?"管理服务暂不可用，请稍后重试。":"网络已断开，请恢复连接后重试。"
}
export function ReadError({error,retry}:{error:unknown;retry:()=>void}){
  const denied=axios.isAxiosError(error)&&[401,403].includes(error.response?.status??0)
  return <Alert type="warning" message={readFailure(error)}
    action={denied?undefined:<Button onClick={retry}>重试</Button>}/>
}
