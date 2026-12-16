import React, {useEffect,useState} from "react";
import axios from "axios";
import {Alert,Button,Space,Spin} from "antd";
import {Command} from "lucide-react";

export const http = axios.create({ timeout: 6000, headers: { "X-Nexus": "console" } });
export const brand = (
  <div className="brand">
    <span>
      <Command size={23} />
    </span>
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
