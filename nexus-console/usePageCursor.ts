import { useState } from "react";

type Pages = { scope: string; page: number; keys: Map<number, string> };
function initial(scope: string): Pages {
  return { scope, page: 1, keys: new Map() };
}

// 游标仅存在当前组件。切换项目、批次或筛选时，第一帧请求就从第一页开始。
export function usePageCursor(scope: string) {
  const [state, setState] = useState(() => initial(scope));
  const current = state.scope === scope ? state : initial(scope);
  if (state.scope !== scope) setState(current);

  function go(page: number, next?: string) {
    const keys = new Map(current.keys);
    // 重新加载后边界可能已变。丢弃失效的后续位置，任意跳页仍由服务端兼容处理。
    if (next && keys.get(current.page + 1) !== next) {
      for (const n of keys.keys()) if (n > current.page) keys.delete(n);
      keys.set(current.page + 1, next);
    }
    setState({ scope, page, keys });
  }

  return { page: current.page, cursor: current.keys.get(current.page), go };
}
