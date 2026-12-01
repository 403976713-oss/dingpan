# 盯盘（Android）

一款运行在 Android 手机上的股票盯盘工具：从公开行情接口取数，在本地计算参数，贴近预设价位时提醒。纯本地运行，无需登录、不上传任何个人数据。

## 原创声明

本项目参数体系与计算方法为**王斌**原创，属于 **王斌方法论**，未经授权不得用于商业用途。

- 抖音账号：**三分王**
- 喜马拉雅账号：**三分王本尊**

## 联系方式

- QQ / 邮箱：**403976713@qq.com**
- 微信：**JSNJGCYX**

## 功能

- **多股票切换**：最多 10 只，支持沪深 A 股（含科创板、创业板）、港股、美股，可在设置页搜索添加、删除并调整顺序。主界面可点击顶部选项卡，或在参数表区域**左右滑动**切换股票（左滑下一只、右滑上一只，首尾循环）。
- **参数表**：按日 K / 周 K / 月 K 三个周期计算 19 项参数（上轨、下轨、各周期均线等），共 57 项；另加 4 项实时行情行（实时价格、当天最高、当天最低、开盘价）与 3 项均价行（实时均价 / 红均 / 绿均，美股与指数自动隐藏）。参数表以实时价格为中心居中显示，滑动后数秒自动回中。
- **实时行情与均价**：新浪 → 东财 → 腾讯三源接力，任一源取到即停止；港股使用新浪实时源以避免延迟。实时均价（VWAP）= 当日累计成交额 ÷ 累计成交量，带合理性校验；红均 = 均价 ÷ 0.98848，绿均 = 均价 × 0.98848。
- **贴价提醒**：可设置接近比例（0–20%）与响铃间隔（0–10 秒）；勾选需要提醒的参数档位，价格贴近时闪烁并响铃。
- **前台服务**：后台定时拉取行情、每日定点自动更新日 K，通知栏显示当前价格。

## 界面

应用固定为竖屏显示。界面分为顶部股票切换栏、控制栏（刷新 / 接近比例 / 提醒 / 设置）、股价区、总参数表几个区域。

## 构建

需要 JDK 17、Android SDK（compileSdk 34）与 Gradle 8.7。

```bash
# 方式一：使用自己的签名密钥
cp keystore.properties.example keystore.properties
# 编辑 keystore.properties，填入密钥库路径与密码
gradle assembleRelease

# 方式二：不配置签名，直接使用默认 debug 签名
gradle assembleRelease
```

产物位于 `app/build/outputs/apk/release/app-release.apk`。

`keystore.properties`、`*.jks`、`local.properties` 均已加入 `.gitignore`，不会提交到仓库；公开仓库中不包含任何签名私钥或密码。

## 数据来源

行情与 K 线均来自公开接口：新浪财经、东方财富、腾讯证券。搜索候选来自东方财富 suggest 接口。本项目为个人学习用途，数据版权归各数据源所有。

## 目录结构

```
app/src/main/java/com/workbuddy/stockmon/
├── MainActivity.java      主界面与参数表渲染
├── SettingsActivity.java  股票设置（搜索添加 / 删除 / 排序）
├── WatchService.java      前台服务：行情轮询、贴价判定、提醒
├── ParamCalc.java         参数计算核心（王斌方法论）
├── QuoteRepo.java         实时行情三源接力与解析
├── Quote.java             行情数据与均价计算
├── KlineRepo.java         K 线拉取与缓存
├── ConfigStore.java       配置读写（config.json）
├── StockSearch.java       股票搜索候选
├── HttpUtil.java          轻量 HTTP 工具
├── UsSession.java         交易时段与会话归属日
└── Bar.java               K 线数据结构
```
