# Study Inbox 接入可行性调研 · 智慧树（知到）与 U校园

**Task BD · 2026-12-16 · 公开资料调研**

**没有账号时，可以列出公开课程、教材、登录入口和开源客户端提到的接口名。无法据此列出某位学生的选课、待办、提交状态或成绩。** 课程是否计学分、任务是否下发、何时截止，都可能随学校、班级和学期改变。两个平台都未找到可匿名查询个人学习记录的官方接口，也未找到面向普通开发者、可申请读取上述记录的公开授权文档。

| 平台 | 登录 | 学生数据 | 无账号可枚举？ | 接入难度 | 可行性与建议 |
|---|---|---|---|---|---|
| 智慧树网 / 知到 | 学校与学号、已绑手机、知到扫码，部分学校统一认证 | 共享课、章节进度、见面课、章测、考试、成绩 | 部分。公开课页和学校发布的选课清单，个人记录不可见 | 中高。课型差异、加密请求、身份校验，打开试卷可能开始计时 | **中**。优先为共享学分课做离线解析和测试。取得许可并核验后，再考虑只读列表适配器 |
| U校园 / U校园 AI 版 | Unipus 统一账号、手机验证或密码、App 扫码，再认证学籍、加入班级 | 班课、教材单元、听说读写进度、作业、测验、成绩 | 部分。可列教材和示例，无法确定班课、激活权益和作业 | 高。版本、班课与教材关联、跨产品考试、第三方接入限制 | **低**（当前直接接入）。AI 版有技术先例，获许可后的技术可行性为中。先做离线解析，暂缓自动同步 |

评级以能否可靠地为本人生成只读待办为准。这里只核对了公开网页、帮助文档、应用商店和 GitHub 公开源码及元数据。未尝试登录、注册、发验证码、扫描路径、遍历编号或调用学生接口，未运行第三方客户端。下文提到的接口和字段均来自静态阅读，未验证线上可用性。未读取 Study Inbox 仓库，表名沿用任务描述，字段均为建议。

## 1. 智慧树网 / 知到

### 公开入口与学生实际使用

- [智慧树网](https://www.zhihuishu.com/)提供大学共享课、智慧课程和直播等入口，移动端为[知到](https://apps.apple.com/cn/app/%E7%9F%A5%E5%88%B0/id1255358463)。[学生帮助中心](https://www.zhihuishu.com/supportService/page/stu/index.html)涵盖选课、视频学习、见面课、作业考试和成绩。
- **公开课程范围**　首页的[大学共享课入口](https://www.zhihuishu.com/portals_h5/2clearning.html)依赖页面渲染。公开的[《Python程序设计》课程页](https://coursehome.zhihuishu.com/courseHome/1000003685)能读到课名、学校、教师、学分、学时和多学期开课状态。[南通大学杏林学院选课通知](https://xlxy.ntu.edu.cn/2026/0828/c3057a297599/page.htm)也列出了某学期可选课程。可以整理已发布的目录样本，无法保证取得全量目录。
- **个人选课与截止时间**　[官方选课 FAQ](https://www.zhihuishu.com/supportService/page/stu/qaDetail/xuanke.html?questionId=1202)说明，教务选课后可能还需学校导入名单和学生确认。自行搜索加入的同名公开课可能不计学分。[河南医药大学操作说明](https://www.hamu.edu.cn/dwbksgzb/info/1105/2699.htm)列出了应核对的课程角标。[平台选课通知](https://www.zhihuishu.com/columnsapp/shuxia/special/m/specialcxxqMobile.html)说明学校可以自定学习周期、考试窗口、成绩核算和发布方式，并提到校方教务数据对接。后者值得通过学校了解授权范围。

### 登录和只读范围

[网页登录页](https://passport.zhihuishu.com/login)列出手机号加密码、学校与学号加密码、知到扫码及微信登录，并含图形验证码、异常登录短信验证等提示。页面文案不能说明每次都触发验证，也不能保证微信已绑定学校身份。依[官方登录 FAQ](https://www.zhihuishu.com/supportService/page/stu/qaDetail/zhucedenglu.html?questionId=1101)及[校方流程](https://www.hamu.edu.cn/dwbksgzb/info/1105/2699.htm)，首次使用校方导入的账号通常要核对身份、绑定手机、确认课程。学校也可能发专属入口，例如[黑龙江大学要求统一身份认证](https://jwc.hlju.edu.cn/info/1040/3091.htm)。

学生可在“作业考试”的未上交、已上交列表查看章测和考试，主观题可能待批。**不要为补齐截止时间而打开试卷。** 打开试卷可触发倒计时，到时系统会自动交卷，查看某些章测作答情况也可能改变重做资格。适配器应只读列表信息，提醒链接也只指向列表页。[作业考试 FAQ](https://www.zhihuishu.com/supportService/page/stu/qaDetail/zuoyekaoshi.html?questionId=1401)

视频观看进度、学习进度得分、已发布的平台总成绩和教务成绩应分开。平台的进度得分还可能考虑章测完成情况，学校可另行调整成绩。[成绩 FAQ](https://www.zhihuishu.com/supportService/page/stu/qaDetail/chengji.html?questionId=1503)

[智慧树注册协议第 3、5 节](https://www.zhihuishu.com/user/protocal.html)和[知到协议第 4、6 节](https://www.zhihuishu.com/columnsapp/student/UserPrivacyProtocol/baiduProtocol.html?origin=zhsapp&type=privacy)限制未经许可的探查、作弊工具与逆向工程。[山东财经大学通知](https://jwc.sdufe.edu.cn/info/1015/4507.htm)列有不诚信学习被锁号、成绩清零的风险。两平台的首期范围均排除播放、签到、进度上报、重做、考试作答和提交操作。

## 2. 外研社 Unipus / U校园

### 先确认版本，再确认班课

| 入口 | 可核对的内容 | 不能由此推断 |
|---|---|---|
| [U校园](https://u.unipus.cn/) · [学生端下载](https://app.unipus.cn/u/apd.html) · [App Store 旧版](https://apps.apple.com/cn/app/u%E6%A0%A1%E5%9B%AD%E5%AD%A6%E7%94%9F%E7%AB%AF-%E6%97%A7%E7%89%88/id1275863699) | 面向高校外语学习，涵盖数字教程、在线作业、测试和反馈 | 旧版接口能否用于当前学期或 AI 版 |
| [U校园 AI 版](https://uai.unipus.cn/) · [5.0 门户](https://ucloud.unipus.cn/) · [AI 版 App](https://apps.apple.com/cn/app/u%E6%A0%A1%E5%9B%ADai%E7%89%88/id1672267376?platform=ipad) | [外研在线数字内容目录](https://www.unipus.cn/product/DigitalContent/)和[《新视野大学英语》第四版介绍](https://heep.fltrp.com/special/xinshiye4/course.html)介绍教材系列、单元练习、测试和学习报告功能 | 该生加入了哪个班、激活了哪册、哪些单元必修、是否已交 |
| [iTEST](https://itestcloud.unipus.cn/) | [深圳大学修读指南](https://sfllab.szu.edu.cn/info/1031/3057.htm)将 U校园学习与 iTEST 考试列为两个入口，账号可通用 | U校园考试汇总是否覆盖所有 iTEST 场次，须按校核实 |

[Unipus 登录页](https://sso.unipus.cn/sso/login)有手机号、邮箱或用户名加密码、Unipus App 扫码和第三方登录入口，并有按业务要求二次验证的提示。[旧版隐私协议](https://app.unipus.cn/privacy/ucampusprivacy.html)描述手机号短信验证和学生身份认证。[外研社 AI 版指引](https://heep.fltrp.com/contents/290661364551258112?type=1)说明首次用手机验证码可自动注册，已有账号可用密码。[AI 版下载页](https://uai.unipus.cn/official/download)提供移动端入口。校内学习还涉及学校、姓名、学号认证，按邀请码或二维码入班，部分教材需另用数字课程码激活。[中国海洋大学通知](https://jwc.ouc.edu.cn/2025/1010/c6517a508356/page.htm)和[AI 版隐私政策第 1 节](https://app.unipus.cn/privacyUCloud/privacy.html)还说明了学校采购、认证及班级的关系。空账号无法验证这些数据。

[账号协议](https://sso.unipus.cn/sso/registerAgreement.html)提到第三方账号绑定，[AI 版 SDK 清单](https://app.unipus.cn/privacyUCloud/agreement-share-list.html)列明异常登录场景使用极验、微信 SDK 用于分享。微信登录和校方统一认证能否使用，仍要在目标学校核对。Unipus 跨产品通行证与学校单点登录应分别核对。

### 学生数据和接入限制

学生常用功能包括[读写、视听说教材](https://heep.fltrp.com/special/xinshiye4/structure-1.html)、听力练习、口语跟读、单元进度、老师布置的作业和成绩。[官方培训目录](https://ucourse.unipus.cn/archive/course/6566/lesson/61383)分别列出教程学习策略、作业、学情和综合成绩。教材中的练习可能只用于自学，不能把每个音频或未完成小节都生成一条待办。

[外研在线开放平台](https://open.unipus.cn/docs/guide/)有公开 API 文档，列出的能力为作文批改、口语测评、词典等，未见学生班课、作业和成绩读取授权。[Unipus 用户服务协议第 5.2 条](https://sso.unipus.cn/sso/agreement.html)对第三方工具接入、登录使用和处理交互数据设限，列明法律允许或取得书面许可的例外，第 9、11 节涉及违约及账号限制。**学生同意提供本人信息，不能单独证明平台允许第三方自动接入。** 因此先确认平台或校方已有的授权渠道，当前不建议发布直连或后台同步功能。

## 3. 公开客户端的证据

按 `zhihuishu`、`智慧树`、`知到`、`unipus`、`U校园`、`ucampus` 检索 GitHub，选取能说明课程、待办或版本差异的项目。[智慧树主题](https://github.com/topics/zhihuishu)与 [Unipus 主题](https://github.com/topics/unipus)可作补充索引。**日期为调研时默认分支最新提交的 UTC 日期**，点击日期可核对提交，许可证按 GitHub 仓库元数据标注。代码可见性、开源许可、平台访问许可互相独立。未复用或运行刷课、答题代码。

### 智慧树

| 仓库 | 许可证 | 最后提交 | 与收件箱相关的读取线索及局限 |
|---|---|---|---|
| [pjm314159/zhs](https://github.com/pjm314159/zhs) | [GPL-3.0](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/LICENSE) | [2026-11-29](https://github.com/pjm314159/zhs/commit/4f3694cbd3f2809b232dff71592c9a9de58f2d3a) | 区分共享课、Hike、AI 课。[共享课与进度](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/src/zhs/zhidao/course.py#L41-L191)含 `queryShareCourseInfo`、`queryCourse`、`videolist`、`queryStuyInfo`。另有[作业列表](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/src/zhs/zhidao/homework/scanner.py#L114-L137) `getStudentHomework` 和[期末考试列表](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/src/zhs/api/zhidao_exam_api.py#L42-L61) `getStudentFinalExam`。各模块请求封装不同 |
| [VermiIIi0n/fuckZHS](https://github.com/VermiIIi0n/fuckZHS) | [MIT](https://github.com/VermiIIi0n/fuckZHS/blob/04cbbb8bebcf80f13e7589286bb95be2b6ed3a9d/LICENSE) | [2025-10-28](https://github.com/VermiIIi0n/fuckZHS/commit/04cbbb8bebcf80f13e7589286bb95be2b6ed3a9d) | [课程和视频进度](https://github.com/VermiIIi0n/fuckZHS/blob/04cbbb8bebcf80f13e7589286bb95be2b6ed3a9d/fucker.py#L648-L665)沿用 `queryCourse`、`videolist`、`queryStuyInfo`，[校内课](https://github.com/VermiIIi0n/fuckZHS/blob/04cbbb8bebcf80f13e7589286bb95be2b6ed3a9d/fucker.py#L861)使用 `getMyCourseList`。可交叉核对课型，播放自动化部分不适用 |
| [notnotype/zhihuishu-cli](https://github.com/notnotype/zhihuishu-cli) | 未见许可证 | [2023-11-28](https://github.com/notnotype/zhihuishu-cli/commit/180e9653a3960f482f532e4a9b6b2d35d5832b7b) | 自称知到终端客户端。[早期实现](https://github.com/notnotype/zhihuishu-cli/blob/180e9653a3960f482f532e4a9b6b2d35d5832b7b/zhihuishu.py#L255-L322)使用 `onlineservice` 和 `studyservice` 的共享课、视频与进度查询，域名和路径与新项目不同。不能证明现行原生 App 协议，未见可复用授权 |
| [luoyily/zhihuishu-tool](https://github.com/luoyily/zhihuishu-tool) | [GPL-3.0](https://github.com/luoyily/zhihuishu-tool/blob/8797e751c473753d583a025214fc7aeb39c6d539/LICENSE) | [2023-03-03](https://github.com/luoyily/zhihuishu-tool/commit/8797e751c473753d583a025214fc7aeb39c6d539) | 已归档、停止维护。[课程分类](https://github.com/luoyily/zhihuishu-tool/blob/8797e751c473753d583a025214fc7aeb39c6d539/zhs_api.py#L239-L249)有共享与校内两条路径，[章节和进度](https://github.com/luoyily/zhihuishu-tool/blob/8797e751c473753d583a025214fc7aeb39c6d539/zhs_api.py#L466-L483)有 `videolist`、`queryStuyInfo`。仅作历史对照 |

[服务域名配置](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/src/zhs/config.py#L110-L120)将共享课、学习、作业、期末考试分别放在 `zhihuishu.com` 下的 `onlineservice-api`、`studyservice-api`、`studentexam-api`、`taurusexam-api`。`queryStuyInfo` 为源码原拼写。[请求封装](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/src/zhs/api/encrypted_query.py)涉及不同模块的加密、时间戳和可选签名。由此只能确认第三方写过这些客户端，无法据此确定现行签名、会话有效期或通用成绩接口。

### U校园

| 仓库 | 许可证 | 最后提交 | 与收件箱相关的读取线索及局限 |
|---|---|---|---|
| [xiaomai1011/StudyNext](https://github.com/xiaomai1011/StudyNext) | [MIT](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/LICENSE) | [2026-12-14](https://github.com/xiaomai1011/StudyNext/commit/944fa56cfa4724ff1a6fe05e30a915ccc194f04a) | **与本需求最接近**。[AI 版 5.0 架构](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/docs/ARCHITECTURE.md#L198-L210)和[读取方法](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/src/main/integrations/unipus/client.ts#L180-L285)涉及课程、作业、考试、成绩、通知与教材进度。依赖本人已登录的网页会话，覆盖范围未经本次实测 |
| [Zzj-klwgxdz/UnipusAI](https://github.com/Zzj-klwgxdz/UnipusAI) | [GPL-3.0](https://github.com/Zzj-klwgxdz/UnipusAI/blob/cd3ef27f3c42aa14f8b59ccaa20a08cb8c368ea8/LICENSE) | [2026-12-14](https://github.com/Zzj-klwgxdz/UnipusAI/commit/cd3ef27f3c42aa14f8b59ccaa20a08cb8c368ea8) | [首页与书架](https://github.com/Zzj-klwgxdz/UnipusAI/blob/cd3ef27f3c42aa14f8b59ccaa20a08cb8c368ea8/src/api/course.rs#L222-L389)含 `getHomeCourseListByStudent`、`my/bookshelf`，区分班级与个人学习。[教材服务](https://github.com/Zzj-klwgxdz/UnipusAI/blob/cd3ef27f3c42aa14f8b59ccaa20a08cb8c368ea8/src/api/session.rs#L643-L660)含 `v2/course_progress` 与 `v3/content`。[文档](https://github.com/Zzj-klwgxdz/UnipusAI/blob/cd3ef27f3c42aa14f8b59ccaa20a08cb8c368ea8/ARCHITECTURE.md#L45-L52)提及内容加密，教材覆盖有限 |
| [YSJohnson/UnipusAI-Helper](https://github.com/YSJohnson/UnipusAI-Helper) | [AGPL-3.0](https://github.com/YSJohnson/UnipusAI-Helper/blob/e84745cb5f0d1f3e893702248687a7d9e1e1bc7f/LICENSE) | [2026-12-15](https://github.com/YSJohnson/UnipusAI-Helper/commit/e84745cb5f0d1f3e893702248687a7d9e1e1bc7f) | [目录解析](https://github.com/YSJohnson/UnipusAI-Helper/blob/e84745cb5f0d1f3e893702248687a7d9e1e1bc7f/userscript/src/browser/courseCatalog.ts#L866-L935)依赖 `ucloud.unipus.cn/app/cmgt/resource-detail/` 页面和新旧目录结构，[教材页](https://github.com/YSJohnson/UnipusAI-Helper/blob/e84745cb5f0d1f3e893702248687a7d9e1e1bc7f/unipus_helper/course_catalog.py#L284)涉及 `ucontent.unipus.cn`。网页结构变动会影响解析 |
| [dummerchen/Ucampus](https://github.com/dummerchen/Ucampus) | [GPL-2.0](https://github.com/dummerchen/Ucampus/blob/21190df007a71f8e9bb80caa7ff3c1728ee3b71d/LICENSE) | [2021-05-22](https://github.com/dummerchen/Ucampus/commit/21190df007a71f8e9bb80caa7ff3c1728ee3b71d) | [旧版说明](https://github.com/dummerchen/Ucampus/blob/21190df007a71f8e9bb80caa7ff3c1728ee3b71d/README.md)提及 `uexercise.unipus.cn` 下的 `clsExam` 相关测验详情，相关说明已划掉，项目标注暂停维护。不能用于判断 AI 版待办覆盖 |

以下按服务列出 U校园 AI 版的查询功能。依据是 [StudyNext 客户端](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/src/main/integrations/unipus/client.ts#L180-L285)及[分段读取逻辑](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/src/main/integrations/unipus/pull.ts#L110-L156)，表中仅列与收件箱有关的路径片段。未调用任何学生数据接口。

| 服务 | 源码中的读取操作 | 判断 |
|---|---|---|
| `uai.unipus.cn` | `cmgt/course/getCourseListByStudent`、`tla/courseStudyStrategy/detail`、`tla/courseStudy/courseDetail` | 班课、学习策略与教材详情分开，首页、书架和班课清单可能返回不同集合 |
| `uai.unipus.cn` | `hwucs/student/work/list`、`lsa-sc/student/score/user-score`、`nca/notification/searchMessageList` | 作业分页、课程成绩、通知各自独立，通知仅作辅助 |
| `ucloud.unipus.cn` | `portal/v1/homework/student-aggregation`、`portal/v1/exam/student-exams` | 门户可能聚合多个来源，需核对重复项与跨平台考试缺项 |
| `ucontent.unipus.cn` | `course/api/course`、`course/api/v2/course_progress` | 教材目录与进度可单独缺失，不能因此清空班课或作业 |

两款产品的 App Store 页面可验证产品身份、版本与用途。未找到现行原生 App 请求签名、有效期或开放授权的官方技术说明。没有下载或反编译 App，也没有把 Web 客户端的行为推定为 App 行为。

## 4. 对应 Study Inbox 的数据

以下是给离线解析器用的语义映射。平台字段名来自第三方模型，需用本人可见的信息核对。`online_courses` 对应本人实际修读的一次开课或班课，`tasks` 对应明确下发的任务。两表的实际列名、约束、可空性尚未核实。

| 对象 | 智慧树候选字段 | U校园 AI 版候选字段 | 建议处理 |
|---|---|---|---|
| `online_courses` 课程 | [模型](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/src/zhs/zhidao/models.py#L17-L42)中的 `courseId`、`recruitId`、`courseName` | [解析器](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/src/main/integrations/unipus/parsers.ts#L193-L277)中的 `schCourseId`、`classId`、`semesterName`、`courseResourceList` | 按平台、本地用户、开课实例和学期区分。ID 保留字符串，同名跨班或重修不合并，一门班课可有多册教材 |
| 课程进度 | [章节与视频](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/src/zhs/zhidao/models.py#L54-L87)中的 `chapterId`、`lessonId`、`watchState`、`studyTotalTime` | 课程或教材的 `finishPointNum`、`totalPointNum`，[单元策略](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/src/main/integrations/unipus/parsers.ts#L327-L393)中的 `studyEndTime` | 优先使用平台明确展示的进度，保留单位与范围。必修项、全部资源、观看秒数分别处理。分母缺失或为零时进度未知 |
| `tasks` 作业、章测 | [作业模型](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/src/zhs/zhidao/homework/models.py#L36-L55)中的 `id`、`examId`、`examName`、`state`、`endDate` | [作业解析](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/src/main/integrations/unipus/parsers.ts#L703-L840)中的 `workId` 或 `assignmentId`、`workEndTime`、`submitStatus`、`rateStatus` | 记录课程关联、来源、任务类型、标题、起止时间和提交状态。在本人和开课实例范围内，按来源、类型、稳定任务 ID 去重。已交待批停止催交，明确退回后再提醒 |
| `tasks` 考试 | [考试模型](https://github.com/pjm314159/zhs/blob/4f3694cbd3f2809b232dff71592c9a9de58f2d3a/src/zhs/zhidao/exam/models.py#L31-L49)中的 `startTime`、`endDate`、`limitTime`、`studentStartTime` | [考试解析](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/src/main/integrations/unipus/parsers.ts#L843-L865)中的 `examId`、`startTime`、`endTime`、`examStatus`、`answerStatus` | 单独保留开放窗口、答题时限与个人状态。补考保留独立场次。无法关联班课时先待核对，避免仅按标题关联 |
| 成绩 | 章测分、已发布的平台总成绩 | [成绩解析](https://github.com/xiaomai1011/StudyNext/blob/944fa56cfa4724ff1a6fe05e30a915ccc194f04a/src/main/integrations/unipus/parsers.ts#L897-L960)中的 `showScore`、`totalScore`、`templateScoreList` | 首期默认不采集。获许可且确有需求时作为只读附属信息，未发布或隐藏保持空值，零分保留，不生成新任务 |

### 没有账号时能做的工作

现在可以根据公开字段构造合成样本，编写离线解析器，测试课程关联、状态转换、时间解析及去重。下表是测试设计，本次没有实现适配器或运行线上测试。

| 合成输入 | 预期结果 |
|---|---|
| 同名公开课和学校共享课，或同一教材出现在两个班和个人书架 | 只认已确认的开课实例，班级不互相覆盖，自学资源不自动生成待办 |
| 智慧树章测已交但未评分，期末仅有开放窗口和 90 分钟时限 | 章测不再催交。显示考试窗口与时限，不能推算个人已经开考 |
| U校园作业在本平台与门户各出现一次，后来从未交变成已交待批 | 仅在来源与稳定 ID 一致时合并，保留最新明确状态。重复导入不增加任务 |
| 只有单元截止日期、时间缺时区、秒与毫秒时间戳混用、成绩隐藏或为 0 | 记录原始精度，时区未证实时不发精确提醒。未知时间不补造，隐藏分和零分分开 |
| 第二页失败、教材不可用、返回登录页或安全验证、某状态码未知 | 明示部分结果或需要重新登录，保留上次成功快照。缺页不删课，不将任务判为完成。遇到验证停止同步 |

## 5. 有真实学生配合后，先验证什么

**让学生在官方客户端自行登录并核对，不交出账号。** 优先使用本人转述的字段、脱敏截图或允许分享的官方导出。去掉姓名、学号、校内身份、同学信息、二维码、邀请码和链接参数。不要索取密码、验证码、Cookie、令牌、完整网络日志、试题或音视频。两家隐私政策均说明会使用 Cookie 等技术判断登录状态，也提供索取个人信息副本的途径。副本的范围、格式、时效和是否含待办仍需确认。[知到隐私政策](https://www.zhihuishu.com/columnsapp/student/UserPrivacyProtocol/PrivacyPolicy.html?appType=1) · [U校园 AI 版隐私政策](https://app.unipus.cn/privacyUCloud/privacy.html)

1. **智慧树样本。** 找有当期已确认共享学分课的学生，核对课程卡片、课型、学期、章节进度、未交和已交列表、考试窗口及成绩发布标记。若已有重修、补考或校内课，分别对照。核对开课 ID 是否跨学期变化、章测和考试是否共用标题或编号。只看列表，不打开试卷或重做入口。
2. **U校园样本。** 先记录学校实际使用的版本和入口。选已入班、已激活教材的学生，对照班课、书架、必修单元、教师作业、门户汇总及已发布成绩。若有听力任务，确认它属于自学资源、必修学习点还是单独作业。问清 iTEST 是否另行通知，核对一课多教材、同册多班、截止时区和延期规则。
3. **接入许可与会话。** 先向校方或平台确认是否有允许第三方读取的接口、导出、字段范围、频率和撤销方式。获许可后才验证机器可读字段、分页、空列表、授权范围及会话过期表现。两个平台均未查到稳定的会话有效期，不能用验证码有效期推算。过期、换号或验证中断时停止，需本人重新认证，不循环重试。
4. **验收。** 用前后两次正常学习时的列表核对一项自然发生的状态变化。逐项对齐课程归属、待办数、截止时间和已交标记，确认重复导入不重复提醒、部分失败不丢记录、账号切换不串数据。网页截图只够验证展示语义，无法证明接口返回的字段、类型或稳定性。

**排期建议。** 先做智慧树共享课的离线模型，首期只考虑课程、进度、章测和考试窗口。U校园 AI 版可并行准备作业和班课样本，把旧版、iTEST 与成绩同步留给单独验证。若无获准的读取方式，两者都保留手动录入或经许可的文件导入，不发布自动同步。
