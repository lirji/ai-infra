"""按节点可用显存对多卡部署做保守预检。输入来自运维实测，不预设硬件。"""
from math import ceil
import json,sys

def capacity(nodes,weights_mib,workspace_mib,layers,kv_heads,head_dim,element_bytes,
             context,concurrency,tp,pp,replicas,block=16):
    sizes=(weights_mib,workspace_mib,layers,kv_heads,head_dim,element_bytes,context,concurrency,tp,pp,replicas,block)
    if any(type(v)!=int or v<1 for v in sizes) or layers%pp or kv_heads%tp:
        raise ValueError("需要正整数和均匀分片，复制 KV 头的部署需单独核算")
    # 每层同时保留 K、V。保守地不将前缀共享计入保证容量。
    per_token=2*(layers//pp)*(kv_heads//tp)*head_dim*element_bytes
    tokens=ceil(context/block)*block
    base=ceil(weights_mib/(tp*pp))+workspace_mib
    required=base+ceil(per_token*tokens*concurrency/2**20)
    slots=[]
    if not isinstance(nodes,dict):raise ValueError("需要按节点分组的可用显存")
    for name,cards in sorted(nodes.items()):
        if not isinstance(cards,list) or any(type(v)!=int or v<=0 for v in cards):
            raise ValueError("每卡可用显存须以 MiB 表示")
        eligible=sorted((v,i) for i,v in enumerate(cards) if v>=required)
        for i in range(0,len(eligible)-tp*pp+1,tp*pp):
            group=eligible[i:i+tp*pp]
            slots.append(dict(node=name,cards=[idx for _,idx in group],
                sequences=(group[0][0]-base)*2**20//(per_token*tokens)))
    if len(slots)<replicas+1:
        raise ValueError("同机可用卡或显存不足以承载所有副本和滚动更新")
    return dict(bytes_per_token_per_card=per_token,required_mib_per_card=required,
                slots=sorted(slots,key=lambda s:s["sequences"])[:replicas+1])

if __name__=="__main__":print(json.dumps(capacity(**json.load(sys.stdin)),indent=2))
