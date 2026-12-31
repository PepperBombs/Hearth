# Hearth Spaces 设计原型

这里有两版，都是**设计原型**，不是已交付能力，也没有连接 Hearth 后台。都用浏览器直接打开，不用安装，不用联网。

- [第二版 Hearth-Spaces-V2.html](Hearth-Spaces-V2.html)：以「我的数据」为中心，已接受为演示，所有者的意见待收。
- [第一版 Hearth-Spaces.html](Hearth-Spaces.html)：以聊天为首屏，保留作对照。

## 第二版

### 真的能用

- 三个并列的去处：聊天、我的数据、Spaces。打开就是「我的数据」，那里的事不经过聊天也能做完。每个画面有自己的地址，浏览器返回键有效。
- 我的数据：61 条互相关联的演示内容放在同一个列表里，包括文件与来源、对话、记忆、决定、Space 内容、授权和访问记录。聊天和 Spaces 用的是同一批对象。
- 搜标题和全文，命中处标出。类型、状态、来源、谁能看、时间可以叠加筛选，按时间或名字排。
- 每条都能看到原文、出处、确认状态、现在谁能看、版本和相关内容。能做的事按类型不同：确认、改出新版、比较版本、停用来源、收回授权、删除。
- 删除前列出实际后果，由真实关系算出：哪些内容跟着删，哪些没有出处了，哪些授权会停。几秒内可以撤销，但停掉的授权不会恢复。
- 多选导出和删除。导出是真的下载文件（JSON 或 Markdown），只含选中的内容，并标明是演示数据。
- 访问记录不能改也不能删，删除内容后只留记录，不留内容。
- 五种 Space：阳台、外婆的菜、周四羽毛球是现成的，灵感罐和没想通的可以新建。第一版的创建、修改、撤销、固定、改名、删除都在。
- 键盘：`/` 搜索，上下键翻，回车打开，Esc 关闭。有亮暗两套外观。
- 状态存在 localStorage，键名与第一版不同，互不影响。存不了时改用内存并明说。两个标签页会同步。

### 写好的和编的

没有 AI。Ember 的话和可点的句子全是脚本，自己打的字不会被解读，Ember 会直说听不懂。只有「原样放进去」这一步会一字不改地存下来。人、文件、对话、agent 和模型商都是虚构的。

### 限制

- 授权、删除和访问记录只演示规则，不是安全机制。能打开开发者工具的人可以改任何状态。真正的边界见[安全要求](../docs/SECURITY.md)。
- 「演一次」是模拟 agent 来读，没有真的 agent。
- 不能导入真实文件，新建 Space 只有备好的两种，不满足[产品需求](../docs/PRD.md)里“未预设需求也能生成 Space”的验收。
- 两个标签页在同一瞬间保存时，后保存的会盖掉先保存的。
- 只在 Chrome 157 无头版（Linux ARM64）里验证过，手机为模拟触屏。没有测 Safari、Firefox、真机、真实软键盘和读屏软件。截图字体是 Noto Sans SC。

### 截图

| 画面 | 文件 |
| --- | --- |
| 电脑，列表和内容 | [desktop-data](screenshots/v2/desktop-data.png) |
| 电脑，搜索加筛选 | [desktop-filters](screenshots/v2/desktop-filters.png) |
| 电脑，暗色 | [desktop-dark](screenshots/v2/desktop-dark.png) |
| 手机，列表 | [mobile-data](screenshots/v2/mobile-data.png) |
| 手机，内容 | [mobile-detail](screenshots/v2/mobile-detail.png) |
| 手机，删除前确认 | [mobile-delete](screenshots/v2/mobile-delete.png) |
| 手机，聊天 | [mobile-chat](screenshots/v2/mobile-chat.png) |
| 手机，Spaces | [mobile-spaces](screenshots/v2/mobile-spaces.png) |
| 手机，打开阳台 | [mobile-space-balcony](screenshots/v2/mobile-space-balcony.png) |

## 第一版

### 真的能用

- 灵感罐：放纸条、往上拉抽一张、标记用掉、删除和撤销、搜索。
- 在聊天里改它：加心情、换颜色、罐子和列表互换、收起用过的。每次改动只改声明式定义，不动纸条，可以逐次撤销。第二个 Space（没想通的）由同一个渲染器画出。
- 放上壁炉架、拿下来、改名、删除、重新打开。
- 记忆：确认、纠正并保留旧版、忘掉。猜的不会自己变成事实。
- 授权：允许、不给、收回、到期。决定改出新版本后，旧允许不管新版。
- 状态存在本浏览器的 localStorage。存不了时改用内存并明说。菜单里「从头再来」可以清空。

### 写好的和编的

- 没有 AI。Ember 的话和可点的句子全是脚本，灵感罐来自事先备好的定义。自己打的字不会被解读，Ember 会直说听不懂；只有在「原样放进去」这一步，才会一字不改地存成纸条。
- 阿码、小账、远山模型、窗边小站、所有记忆和示例纸条都是虚构的。

### 限制

- 授权只演示界面和状态变化，不是安全机制。能打开开发者工具的人可以改任何状态。真正的边界见[安全要求](../docs/SECURITY.md)。
- 固定脚本不满足[产品需求](../docs/PRD.md)里“未预设需求也能生成 Space”的验收。
- 只在 Chrome 157 无头版（Linux ARM64）里验证过，手机为模拟触屏。没有测 Safari、Firefox、真机、真实软键盘和读屏软件。
- 界面用系统中文字体，不同设备上字形会不同。截图用的是 Noto Sans SC。
- 同时开两个标签页时，后保存的会盖掉先保存的。

### 截图

| 画面 | 文件 |
| --- | --- |
| 手机，和 Ember 聊天 | [mobile-chat](screenshots/mobile-chat.png) |
| 手机，Space 在对话里成形 | [mobile-space-taking-shape](screenshots/mobile-space-taking-shape.png) |
| 手机，灵感罐 | [mobile-space](screenshots/mobile-space.png) |
| 手机，记忆 | [mobile-memory](screenshots/mobile-memory.png) |
| 手机，授权请求 | [mobile-permission](screenshots/mobile-permission.png) |
| 手机，暗色 | [mobile-dark](screenshots/mobile-dark.png) |
| 电脑，Space 在聊天旁边 | [desktop-space-beside-chat](screenshots/desktop-space-beside-chat.png) |
