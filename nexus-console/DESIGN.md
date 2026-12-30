# NexusAI 项目控制台

使用 React 和 Ant Design 5。src.tsx 的 ConfigProvider 负责组件主题，style.css 的 :root 定义工作区颜色、间距与标题。Studio 的局部明暗模式独立。

- 正文使用 --ink，说明使用 --muted，边界使用 --line，主操作沿用 --accent。背景与文字保持原有配对。
- 页面侧边距使用 --gutter，区块间距使用 --gap，内容内边距使用 --pad。标题使用 --heading 和 --subheading。
- 发布页一次只确认当前项目、候选部署与路由版本。预检提示用 Alert 的状态、图标和文字共同表达。历史与当前结果分开，受限信息按需加载，切换对象立即清空旧结果。
- 窄屏允许说明换行，宽表局部横向滚动，弹窗沿用 Ant Design 的焦点管理与键盘操作。执行 node check-tokens.mjs 与临时站点 business-test.mjs 检查发布流程。

- 影响评审沿用 --pad 与 --gap。候选、评测、范围与评审摘要可复制，在窄屏按列重排。查阅、表决与关联发布相互独立，变更编号清除旧关联。
