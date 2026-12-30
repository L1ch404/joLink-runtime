# Native Seed：在原生构建产物上接管 Java 增量编译

2026-12-30 · 设计草案与验证计划，基线 `a8257e1`。**尚未接入 joLink 产品。**

**目标是扩大 JDT 能服务的项目范围，不是缩短首次构建。** 对一个能用 Maven 或 Gradle 构建、但 joLink 无法用 JDT 从零构建的项目，开发者只改一个普通 Java 方法时，能否直接用 JDT 编译这次改动，保留其余原生产物，并得到与项目正常构建一致的行为？

例如，Gradle 任务从一份协议文件生成 Java 类型，业务类调用这个类型。joLink 不必理解生成器怎样工作，但需要知道它读什么、写到哪里、谁消费这些输出。协议没变时，改业务方法应直接使用已有类型；协议变了，由 Gradle 重新生成，验证新类型、删除的旧类型和业务调用方。若生成器也读取业务源码，就不能跳过它。

这延续了[构建兼容性原则](java-build-compatibility-strategy.zh-CN.md)：能按任务拆就按任务拆，再按模块拆，最后才交还原生构建图。**首次由谁构建、哪些源码可以交给 JDT、这次编辑要重做哪些步骤，是三个不同的问题。**

## 1. 接在哪一步

现有的生成任务复用、原生上游制品缓存、JDT 增量和原生编译会话都保留。先沿用现有选路，正常走 JDT 的项目不增加一次原生对照、Seed 分析或全量扫描。

| 当前遇到的情况 | 拟议处理 |
|---|---|
| 已经能用 JDT，或只需原生构建上游 | 保持现状。已有的二进制依赖边界能解决，就不做 Seed。 |
| **模型判定必须原生编译**，例如多次 execution、额外生成任务、混合语言 | 直接执行需要的原生任务。成功后从实际编译输入和输出里找出可独立更新的 Java 范围。**不要求先失败一次 JDT FULL。** |
| **JDT 首次编译失败，原生编译成功** | 复用这次原生结果和原始诊断；验证能否保留不兼容单元的字节码，让其他源码继续增量。 |
| Probe 在执行前就失败，连目标、任务或实际依赖都没有拿到 | 尚无基线可导入。先解决原生入口和构建事实采集，不把它算成 Seed 成功，也不猜测输出目录。 |
| 原生构建本身失败 | 返回真实失败，不使用上次成功产物冒充本次结果。 |

两个原生成功入口汇合在同一处：

```text
原生构建成功 → 确认实际输入、输出及归属 → 划出可接管的 Java 源码
    ├─ 无法独立更新 → 继续用现有原生后端，记录未解决的原因
    └─ 能独立更新 → 用原生 class 建立 JDT 工作区（Seed）
                       ↓
              普通编辑 → JDT 增量 → 测试 / 应用更新
              原生输入变化 → 刷新必要任务 → 更新基线 → 恢复增量
```

只在[冷编失败重试](../src/jolink_runtime/launch/compiler_backend.py)里加逻辑，会漏掉编译前就走原生的项目。复用 [Maven](../src/jolink_runtime/launch/maven_native_session.py) 和 [Gradle](../src/jolink_runtime/launch/gradle_native_session.py) 的原生任务执行入口，在公共层消费 [NativeCompileSession](../src/jolink_runtime/launch/native_compile_session.py) 已有的输入记录、输出映射、内容差异和删除清单。编译、选测和启动共用接管判断，不在每个 MCP 工具里单独选路。

先做一个对照：如果只是上游产物挡住了 JDT，能否直接复用[上游二进制缓存](../src/jolink_runtime/launch/native_upstreams.py)，让下游正常走 JDT？能解决就优先用这条短路径，单独统计。只有需要在**同一编译范围里保留原生 class 并接管部分源码**时，才验证 Seed 带来的额外收益。

## 2. 原生构建必须交给 JDT 什么

以**一次实际编译的范围**为单位。一个模块可能包含多个 Maven execution、Gradle SourceSet、语言或 release，不能把所有 `.class` 扁平化到一个目录。优先从已有 Probe、实际任务输出和工作区索引取以下事实，缺什么再补什么。

| 需要确认 | 用途 |
|---|---|
| 模块、源码根、选中的文件、main/test、任务或 execution、目标 release | 找到每个 Java 单元实际在哪一层编译。相同二进制名在不同版本层可以同时存在。 |
| 实际编译 JDK、语言级别、目标平台、编码、有序 classpath / module path、影响产物的参数 | 在 JDT 中还原本次 Java 编辑需要的环境。运行 JVM 不能替代编译 JDK。 |
| 源码对应的全部 class、生成源码、资源、归档及加工后的产物 | 替换同一源码的整组输出，清掉旧内部类、匿名类和第二个顶层类；保留不属于该源码的文件。 |
| 生产任务、实际输入、输出及其消费者 | 决定什么时候必须重新生成、编译其他语言或执行编译后处理。 |

只接受与本次成功构建对应的结果，或已验证可复用的同一份缓存。Gradle 的 `UP-TO-DATE` / `FROM-CACHE` 可能没有 javac 回调，仍要检查实际输出是否齐全。只有旧的 `target/classes` 或 `build/classes` 不能证明对应当前源码。构建期间又发生的编辑不能被登记成已编译。

优先使用构建记录和已有源码映射。包名、`SourceFile`、内部类归属可补充映射，但路径与包名不一定一致，调试信息可能缺失，同名类型也可能来自不同源码根。无法唯一归属时，不能靠文件名或 `Foo$*` 猜测并删除。

### 划分可更新源码和必须保留的产物

- **交给 JDT 的 Java**：源码和对应的原生 class 一起交给 JavaBuilder。首次按真实 JDT FULL 生命周期建立类型映射、引用关系和资源变化记录，写入 joLink 私有输出。之后由 JDT 选出受影响文件。不手写 `state.dat`，不自研 direct-javac。
- **原生保留部分**：把独立的上游、多语言、生成或版本层产物作为有序二进制输入。能作为二进制消费的就不再把同一类型作为另一份源码编译。无法拆开的联合编译或原地增强仍交给原生。若非 Java 代码反向依赖 Java，不能只验证 Java 能读到它，还要验证 Java 改动后它是否需要重建。
- **ECJ 能解析但分析报错的单元**：即使 JDT 拿到了引用集合，也不假定完整。只在原生构建成功且归属明确时研究隔离。保留原始诊断，不按文件名、报错文案或报错数量放行。对完全无法解析的源码另找二进制边界。

同一运行视图不能同时暴露接管前后的两份类。尤其不能只把增量目录放在旧目录之前：删掉 `Foo$Old.class` 后，类加载器仍可能从后面的旧目录把它找回来。测试和应用应消费各自完整、无重复的产物视图，保留各自的资源和类加载顺序。

**不能从一次构建结果推断未来行为。** 例如，同一个编译动作可能只追加诊断参数，也可能每次都改写方法体。两者首次都能产出完整 class。前者可验证是否允许直接增量；后者必须对新 class 再执行加工。无法分辨时保留该原生步骤，不把“有 class”当成“可以绕开任务”。

## 3. 一次编辑如何决定由谁处理

先按现有输入记录找变化，只检查受影响的范围。下面是首轮实验的判定假设，不是对所有项目的支持承诺。

| 变化 | 拟议行为 |
|---|---|
| 无变化，包括重开 MCP | 复用工作区，不重跑 Probe、原生编译或 Seed。 |
| 已接管的普通 Java 方法体 | JDT 增量。检查实际编译单元、错误、class 增删和结构变化；不要求用户提供改动文件清单。 |
| 不可信源码被直接编辑，或被 JDT 间接选中 | 不发布本轮 JDT 输出。让原生工具编译最新源码，成功后重建受影响基线。不能只看最初编辑的文件。 |
| 常量、声明、类型增删或注解变化 | 如果影响范围包含引用不可信的单元且无法排除影响，交还相应原生范围。独立、可信的 JDT 模块仍按原有规则增量。 |
| 生成输入、其他语言、处理器、编译参数或后处理输入变化 | 只刷新必要的原生生产步骤和受影响的消费者。原生步骤若读取 Java 产物，必须读到本轮版本。不能拆开就扩大到模块或必要构建图。 |
| 普通业务代码编错 | 保留定位诊断，不因一次编辑错误永久改选后端。只有遇到明确的原生边界才交还构建；取消不触发重试。 |

**恢复比第一次导入更重要。** 原生 A → JDT 编辑得到 B → 再改动触发原生 C 时，C 必须包含 B 的修改和删除，不能只按 B→C 的差异更新仍停在 A 的原生目录。原生刷新失败不推进成功基线；修复后可重新 Seed，再改一个普通方法仍能增量。无法重新 Seed 时保留原生可用结果，区分“原生成功”和“恢复增量成功”。

沿用 [JDT 会话](../src/jolink_runtime/launch/jdt_compile_session.py) 的工作区有效性和[运行产物隔离](../src/jolink_runtime/launch/main_outputs.py)。JDT 失败可能已经写出错误 class、清理其他文件并更新引用或错误标记。不允许测试、应用、HotSwap 消费失败轮的输出；仅拦一个 class、吞掉回调或还原一个状态文件都不构成恢复。无须为此每轮复制整个目录。

## 4. 已有证据与尚未证明的部分

以下为 2026-12-30 独立实验，非产品验收。外部实验包 `jdt-native-seed-poc.zip`（未入库）的 `verify.py` 在本机复跑了 14 个 Worker 会话，含预期失败和故意破坏引用的对照。它用 OSGi Fragment 注册 `ICompilerFactory`，让 ECJ 解析源码、收集引用，跳过 `generateCode()`，把原生 class 装入 `CompilationResult` 交回 JavaBuilder。仍有一次全源码分析。

- **Failsafe**：固定提交的 103 个生产源码配**最小 POM**，不是原项目完整构建。导入的 114 个 class 与 Maven 逐字节相同。重开后改方法只编 1 个文件，等待值 10000 → 10037；改常量自动补编调用方，共 2 个文件，桶数 10 → 20。另用受管 Temurin 21 JRE 确认导入、重开和单文件修改。导入器曾针对 `Fallback.java` 的 3 条特定诊断放行，不能照搬。
- **负对照**：清空引用后，Worker 报成功，调用方仍为 13，干净 Maven 为 23。间接改 `FallbackConfig` 会选中 5 个文件并再次触发原错误；失败的 `Fallback.class` 已含抛出 `Unresolved compilation problem` 的方法体，重开仍有错误。单独重跑 Maven 成功不等于自动恢复已跑通。
- **Lombok**：简单 Getter、调用方报错、内部类删除已验证。另测项目 1.18.34 / Agent 1.18.48，仅改无关方法返回值后，JSON 从仅有 `iFrame` 变成同时有 `iFrame` 和 `iframe`；干净 Maven 仍只有前者。两边均为 1.18.48 时本例一致。见[相关回归](../tests/e2e/test_lombok_jackson.py)。不能把“只改方法体”或“用了 Lombok”当成自动放行依据。
- **结构比较**：JDT 3.46 的 `hasStructuralChanges()` 能识别上述 Jackson 差异以及普通 int、String 常量变化，但实测漏掉浮点正负零、某些数组属性后的注解值和注解默认值变化。替换常量持有类、保留旧调用方时，`1.0 / ZERO` 得到正无穷，干净构建为负无穷。这里测的是字节码比较和混合运行，**尚未证明完整 JavaBuilder 也一定漏编**。该接口不判断方法体行为，默认也排除合成成员，不能代替 HotSwap 判断。

已证明的是单源码根下可以用原生字节码建立持久 JDT 状态。**尚未证明配置阻断项目能通用接管**，也未完成原始构建、Gradle、多模块、复杂 APT 和真实 MCP 的 Seed 交叉验证。

## 5. 六轮 POC

按顺序验证，前两轮就要覆盖一个**没有 ECJ 错误、仅因配置走原生**的最小工程。否则即使所有泛型样本都通过，也没有回答本方案的核心问题。

| 轮次 | 实验与判据 |
|---|---|
| 1 · 简化导入 | 对照原型与“默认 ECJ 完整编译，仅包装 `ICompilerRequestor` 替换输出”。核对报错时是否仍收到完整回调、三组引用、类型归属、诊断及实际写盘内容。检查 class 路径和摘要、跨 Worker 重开、单文件增量及常量传播。默认编译器生成过临时字节码不能算作跳过代码生成。 |
| 2 · 划出可接管范围 | 移除原型的文件名和诊断文案特例。分别覆盖正常 Java 加原生生成物、局部类型推断失败、缺失基础类型、缺失 `SourceFile` 和重名输出。证明能以产物和归属划分范围，分不清时原生路径仍可用。 |
| 3 · 验证漏编风险 | 比较“仅 ECJ 引用”和“补充原生 class 类型依赖”；字节码不能证明源码引用完整。优先比较变化单元的完整输出集合和解析后的字节码属性，不自写 Java 声明解析器。用第 4 节反例、新增重载、第二个顶层类、删除匿名类、间接选中不可信源码验证实际行为。 |
| 4 · 原项目验证 | 按下表使用真实构建脚本，先复现原选路，再尝试接管。每类都要有一次普通 Java 编辑和一次确实需要原生工作的反向编辑。 |
| 5 · 生成物和跨模块 | 验证 Lombok `@Builder`、`@SuperBuilder`、Jackson、MapStruct、Spring 配置元数据，以及上游 → main → test 的传播、增删与重开。区分原生已生成的源码和 JDT APT 自己生成的源码，不能重复生成或遗留旧文件。未证明生成归属时保持相应范围原生。 |
| 6 · 失败、恢复和运行 | 验证 A→B→C、失败后重开、取消后恢复、无改动复用和两种调用顺序。真实 MCP 交叉验证测试与运行隔离，以及含 lambda、enum switch、assert 的首次 javac → ECJ 更新和后续 ECJ → ECJ 更新。记录 HotSwap、明确拒绝后的重启和结果未知，不能把未知当成可安全重试。 |

### 四个容易误判的地方

- **POC 2 / 4 · 多版本输出**：导入 jsoup 时把 `META-INF/versions/<release>/` 作为独立只读层保留，不能把它递归导入基础层。用两个版本含同名类型的对照，检查基础层编辑前后上层字节不变、没有同名冲突，读到的版本与对应原生入口一致。
- **POC 3 · 复用字节码解析，不照搬 HotSwap 策略**：[classfile.py](../src/jolink_runtime/adapters/java/classfile.py) 已能按位读取浮点常量、解析 `AnnotationDefault` 和嵌套注解。上轮三个漏判样本它都能检出。比较解析后的值，不能直接比较指向不同常量池索引的属性字节。只归一化已证明无语义的顺序差异：Failsafe 的 `RateLimiterBuilder` 仅 `SourceFile` 与 `Signature` 属性前后对调，就曾被判为类元数据变化；注解数组元素顺序则必须保留。另查整组文件增删，不把现有类的比较结果等同于整个单元的结果。
- **POC 4 · 编译参数和动作**：按行为复用[现有参数分类](../src/jolink_runtime/launch/compiler_profile.py)。已确认只改变诊断的参数可以试验；未知 `-Xplugin:`、自定义编译动作不能因首次输出完整就跳过。能独立执行则保留该步骤，无法隔离影响则该范围仍交原生。不能只凭名称认定无害或让无关模块退出 JDT。
- **POC 6 · 删除不复活**：原生 A 生成 `Old.class` → JDT B 删除 `Old.java` → C 触发原生增量刷新并重新 Seed。另测删除内部类、删掉某次编译的最后一个输入、缺失 Maven 产物清单。复用[删除追踪](../src/jolink_runtime/launch/maven_native_session.py)与[原生刷新](../java/maven-probe/src/main/java/io/jolink/maven/NativeCompilation.java)，按上一次**原生**输入 A 而非 B 计算差异。在 C 编译、Runner、重启和重开后都不得找到旧类型；加一处仍引用它的代码应编译失败。无法确认归属时不得发布或擅自清理用户目录。

### POC 4：固定样本及反向编辑

[133 项兼容性明细](benchmarks/java-133/compatibility.csv)中，首次选测通过的 117 项有 104 项 JDT、5 项 Maven 原生、8 项 Gradle 原生。首次选测日志中明确发生 JDT 冷编失败再转原生的是 Failsafe 和 Gestalt。另一个口径是[单文件性能配对](benchmarks/java-133/README.zh-CN.md)的 107 项，其中 5 项 Maven 原生、6 项 Gradle 原生。不能把后者全部算成 Seed 可提速项目。

完整提交、JDK、模块、测试类和编辑位置沿用 [jre-40](../tests/regression/java/jre-40.json)、[jre-60](../tests/regression/java/jre-60.json)、[blind-9](../tests/regression/java/blind-9.json)。下表是**待验证目标**。原选测未覆盖编辑点时另加行为探针，原选测结果与探针分开记录。

| 原项目与固定提交 | 原选测 / 问题 | 要证明什么 |
|---|---|---|
| jsoup `d90d5752` · Maven | `TextNodeTest`；多次编译，Java 8 基础层与 Java 11 覆盖层 | 改 `TextNode` 普通方法只更新基础层，核实 class 版本、package-info 和实际加载位置。再改 `src/main/java11`，由原生刷新对应层；对照原生测试目录与多版本 JAR，不假定两者查找顺序相同。 |
| FreeFair `bbefeb55` · Gradle | `compress-plugin / CpioPluginTest`；`UNMAPPED_SOURCE_PRODUCER` | 先查明实际生产任务、输入及输出归属。改非生成的 Java 方法应复用产物；改变或移除生成输入，检查旧文件消失、消费者更新。只有选路原因不能证明具体生成机制。 |
| WireMock `b229b8ba` · Gradle | `UrlPatternTest`；`UNMAPPED_COMPILER_ARGUMENT` | 记录最终参数及来源，核对构建约定中的 `-XDenableSunApiLintControl` 与实际阻断的关系。对照改变参数后的行为；另用能改变字节码的参数或插件作反例，不能按 `-X` 前缀放行。 |
| CycloneDX `83c4d1db` · Gradle | `testJava25 / SchemaVersionMapperTest`；`MIXED_LANGUAGE_SOURCES` | 生产 Java、测试 Java + Groovy。先改 `SchemaVersionMapper`，再改 Groovy 并运行对应测试，确认原生刷新没有丢掉前一次 Java 改动。另加同一生产源码集 Java ↔ Groovy/Kotlin 的双向依赖变体。 |
| Failsafe `ed3f9273` · Maven | `core / RateLimiterBuilderTest`；主源码泛型推断失败 | 使用原父 POM 与处理器配置，重做方法体、常量、直接及间接触发 `Fallback` 的对照。原生刷新后再改普通方法，证明能恢复增量。 |
| Gestalt `f4fb49a7` · Gradle | `gestalt-core / GestaltBuilderTest`；测试源码泛型差异 | 分别从选测、仅编 main 开始。历史上直接选测走原生通过，但先编 main 后再选测失败；必须复测两个顺序，不能因测试侧接入重编整个 main。 |

边界对照：JUnit 4 `890f3c97` 目标为 Java 7，不能因导入了旧 class 就认为当前 ECJ 可以重编。Checkstyle `2e146b00` 在这批记录中是 `MAVEN_COMPILER_EXECUTION_AMBIGUOUS`，先确认能否取得对应 execution 的原生结果，不与旧版注解诊断混为一谈。

在仓库根目录预览这六个样本（不检出项目、不执行 Java 构建）：

```sh
uv run --locked python -m scripts.java_regression --list \
  --project jhy/jsoup --project freefair/gradle-plugins \
  --project wiremock/wiremock --project CycloneDX/cyclonedx-gradle-plugin \
  --project failsafe-lib/failsafe --project gestalt-config/gestalt
```

## 6. 怎样判定值得接入产品

用[现有回归脚本](../tests/regression/java/README.md)复用固定检出、工具链、原生对照和耗时记录。脚本的选测与 class 标记不能替代下面的行为验证。原生对照在独立干净副本中运行，不给产品热路径增加对照编译。

1. **验证普通编辑。** 冷准备 A → 原选测通过 → 改一个可观察的 Java 方法得到 B → JDT 实际增量。记录 Worker 实际构建类型、源码清单、原生任务与耗时。要求行为从 A 变 B，且未为这次普通编辑重跑原生编译；原生任务自己判定无需执行也不算 JDT 接管。
2. **验证复用和隔离。** 真实 MCP 走 `java_compile` → `java_run_tests` → `java_start_app`，另走先启动 A → 改 B → 选测看到 B、旧应用仍是 A → `java_apply_changes` 看到 B → `java_restart_app` 仍是 B。对可共享的 main 输出核对无重复编译；重开 MCP 后无改动编译数为 0。库项目用独立 HTTP 调用方，并核对实际加载的类和资源。
3. **验证原生刷新。** 执行表中反向编辑 C，记录实际执行范围和不能再缩小的原因。对照新构建的行为、生成物和删除清单，再改普通方法 D，检查是否恢复 JDT 增量。增加一次原生编译失败和一次中途取消，确保不会发布旧结果或坏 class。
4. **验证通用性。** 每类至少一个不同结构的独立变体和一个会暴露错误放行的反例。冻结实现后再选未用于设计的开源项目盲测。保留原构建脚本；删参数、关闭插件或换最小 POM 只能用于定位，不计入原项目通过。

单列首次原生准备、Seed 分析、普通编辑编译和端到端等待时间，记录无改动复用、原生刷新次数及恢复增量的结果。毫秒级增量是待验证目标，不是已测收益。正常 JDT 项目同步做前后对照。

**决策标准**：多次编译、生成任务或编译参数、混合语言这三类配置阻断都要有原项目证据。分别报告哪些编辑由 JDT 完成、哪些仍需原生、哪些尚未解决。若只救回 Failsafe 和 Gestalt，只能证明编译器差异路径；若仍需对每个插件手写等价实现，通用接管目标没有达到。任何编译成功却使用旧逻辑、遗漏产物或改变未修改行为的场景，都阻止该范围进入产品。

## 7. POC 1 实测：默认 ECJ 回调可以建立原生基线

2026-12-30 · macOS arm64，joLink `a8257e1`，JDT 3.46 / Eclipse 4.40，Maven 3.9.11、Gradle 8.4、构建 JDK 17。**首轮机制验证通过；建议后续采用默认 ECJ，而不是覆写 `Compiler.process()`。** 不代表可以自动接管任意构建配置。

### 实验方法

1. 用未改动的真实 stdio MCP 调用 `java_compile(scope="main")`，记录后端、原始诊断和原生私有输出。另用离线独立副本运行原构建。未修改 Failsafe / jsoup 的 POM。
2. 用同版本 joLink Worker 和受管 Temurin 21 JRE，在独立目录对比普通 ECJ FULL、原型（跳过生成）、默认 ECJ + 回调替换三种方式。后两者都读取 **MCP 实际生成的原生 class**。实验脚本显式提供 Java 8 平台、源码根和依赖，尚未自动转换 Probe 模型。
3. 只在 Seed FULL 时用 `DefaultCompilerFactory` 包装 `ICompilerRequestor`。先记录原始诊断、生成清单以及每个源单元的三组引用，再交给 JavaBuilder 写出原生字节码。重开后普通编译直接委托默认 ECJ，不再注入原生 class。对照版和新版本各完成原包 14 轮（含负对照与预期失败），另用原项目和配置样本做下面的验证。

### 两种阻塞都能进入实验路径

| 样本 | 当前产品的实际选路 | Seed 导入 | 新进程只改一个方法，和全新原生构建对照 |
|---|---|---|---|
| Failsafe `ed3f9273`，原项目 `core` | JDT FULL 出现 3 条泛型错误，转 Maven | 103 个 Java 单元，114 个 class | 只编 `RateLimiterBuilder.java`，10000 → 10037 ms |
| jsoup `d90d5752`，原项目 | 直接 Maven，无 JDT 失败重试。原生实际执行包描述、Java 8 基础层和 Java 11 覆盖层三次编译 | 102 个 Java 单元，345 个基础 class；另保留 5 个 Java 11 class | 只编 `TextNode.java`，文本由 `a b` 变为 `seed:a b` |
| Gradle 最小工程，两个 Java 文件 | 仅增加 WireMock 构建中见到的 `-XDenableSunApiLintControl` 后，从 `JDT_ELIGIBLE` 变为 `UNMAPPED_COMPILER_ARGUMENT`，直接 Gradle | 2 个 Java 单元，2 个 class | 只编 `Values.java`，22 → 25；再改内联常量，自动补编 `Probe.java`，25 → 36 |

各组导入时对比全部 class 路径和 SHA-256；每次编辑另起 Worker，核对 `reopened`、`INCREMENTAL`、实际编译清单、磁盘差异与 JVM 输出。三组在方法体编辑后再次无改动重开均编译 **0** 个文件。旧运行视图仍返回 A，原生私有目录未被写回。jsoup 仅从新视图加载基础层的 `TextNode` 和独立 Java 11 目录里的 `HttpClientExecutor`，不追加旧 Maven 目录；未验证打包后的多版本 JAR。

默认回调的补充对照中，无错误单元直接保留原 `CompilationResult`，仅更换 `compiledTypes`，三组复测也通过。该次方法体修改的 Worker 构建分别为 169、204、142 ms；包含进程重开的单次调用约 0.84、1.02、0.81 秒。仅为单机单次观测，不含行为探针和原生对照，不能当作 MCP 性能基准。

### 为什么选默认回调

按源码比较限定名、简单名、根名称三组引用（各组排序后取摘要，再逐项核对）。默认回调与普通 ECJ FULL 的 207 个单元全部一致；与跳过生成的原型相比，jsoup 有 50 个单元多出 285 条引用，Failsafe 有 29 个单元多出 168 条，Gradle 样本无差异。按“单元 + 引用组 + 名称”计数，不是 453 个不同类型。主要是 lambda、字符串拼接等引入的 JDK 名称。两版的行为探针都通过，不能据此宣称原型已漏编业务调用方。

`Fallback.java` 默认生成阶段没有提前中止，3 条诊断仍可见，三组引用从 34/41/4 变为 38/45/4，新增的是 `java.lang.invoke` 等名称。**等于默认 ECJ 的引用集合不代表报错源码的依赖完整**。本轮仍使用固定样本的受控诊断隔离；不允许把这种豁免放进产品。

### POC 1 的边界

真实 MCP 只负责验证原有选路和生成原生基线。Seed、重开、编辑和运行探针走独立 Worker 实验，不是 MCP 已支持 Seed；本轮未用 Seed 跑原项目完整测试、应用服务或 HotSwap。jsoup 仍需验证覆盖层自身变化，Gradle 最小样本不能替代 WireMock 原项目。下一步 POC 2 优先验证**从实际构建记录自动划分可接管范围**，去掉手工指定的输出层、平台和诊断特例。

## 8. POC 2 实测：从原生结果划出可接管的 Java 范围

2026-12-30 · 基线 `a8257e1`，独立实验，未改 MCP、Probe、Worker 产品代码。**用同一套划分逻辑跑通了 5 个固定项目和 2 个最小工程的指定编辑。现有持久化数据还不足以直接产品化。** 实验选择模块和观察点，接管器不按仓库名、业务文件名或异常文案分支。

### 实际输入与分层

- 用真实 MCP `java_compile(scope="main")` 获取原生基线。从 `build-world.json` 的模块、`native-state.json` 和原生会话还原输出归属、编译器与有序依赖。复用 [JDK 平台选择](../src/jolink_runtime/launch/jdt_compile_session.py)，区分 source/target 与 release；不再手填 `rt.jar`、依赖 JAR 或 `workspace/0`。实验导入前核验私有输出摘要，无变化时不调用原生构建。
- 用[源码选择](../src/jolink_runtime/launch/source_selection.py)、[包路径映射](../src/jolink_runtime/launch/java_source_layout.py)和现有 class 解析器双向核对。先按模块和版本层分桶，再按二进制包及 `SourceFile` 分组，只收有明确产物的源单元。其他版本层、生成物、包描述、资源和非 Java 输出不交给本次 Java 增量写入。归属冲突时不发布有歧义的范围。
- **Maven 缺口**：jsoup 缓存的 source/target 为 8/11，筛选只含包描述。实验用 Maven 编译记录、各次 `inputFiles.lst` 和实际字节码版本交叉核对，选出 release 8 基础层。日志和状态文件只供实验，不是稳定接口。应直接保留每次编译的结构化事实。当前产品漏检附加源码根见 [U34](java-compatibility-followup-2026-12.md#u34)。
- **Gradle 缺口**：持久化原生路径只有参数摘要，且不为 ECJ 转换处理器。实验在冷准备额外运行现有 Gradle Probe，核对参数摘要、输出和实际处理器路径。FreeFair 未恢复 Lombok 时有 42 条错误，复用现有处理器识别和受管 Agent 后变为 0。应在首次 Probe 留下必要的分类和归属，避免第二次启动。WireMock 运行探针还需要上游资源和运行依赖；按测试运行路径提供，未把它们当成编译依赖。
- **不可信单元**：保留原始错误和行号，先核对平台、依赖和产物，再只对有归属、无语法或层次错误的局部泛型推断诊断尝试隔离，依据 ECJ 的 `IProblem` 类型，不依赖文件名或条数。Failsafe 的 3 条诊断均为 `CannotInferElidedTypes`，仅 1 个单元被标记；间接编辑选中它时整轮不发布。仅凭错误类型无法排除所有环境问题，尚非通用放行规则。

### 修改一个方法，再重开

| 样本 | 自动接管 Java 单元 / 其原生 class | 实际增量单元 | 独立 JVM 观察 |
|---|---:|---:|---|
| jsoup | 94 / 337 | 1 | `a b` → `seed:a b`；另保留 8 个包描述和 5 个版本层 class |
| FreeFair | 39 / 56 | 2 | 改动 `Brotli4jRule`，访问 Lombok 生成的构造器并读到原生 `DefaultVersions`；依赖名从 native-c 变为 edited-c，版本仍为 1.24.0。首次还编了 BasePlugin，再改同一方法只编 1 个 |
| WireMock | 3 / 3 | 1 | 选中模块的 `verboseLoggingEnabled()` 从 false 到 true；31 个没有对应主输出的源码未导入。不是整仓仅有 3 个源码 |
| CycloneDX | 29 / 38 | 1 | 映射结果 VERSION_17 → VERSION_16；未宣称已覆盖 Groovy 测试 |
| Failsafe | 99 / 110 | 1 | 等待值 10000 → 10037；另保留 4 个包描述 |
| Gradle 参数样本 | 2 / 2 | 1 | 22 → 25 |
| Gradle Java + Groovy | 1 / 1 | 1 | 原生 Groovy 调用方读到 Java 返回值 11 → 18；保留 Groovy 输出，排除的错误源码未参与编译 |

接管数仅统计目标主输出中可替换的部分，不含只读类。七组均核对首次组装的 class 文件与原生基线逐字节相同，重开后的实际增量单元及新旧视图隔离，再次无改动重开均为 0。把相同编辑应用到干净副本，独立原生构建的目标 class 路径集合和探针结果均匹配。对照复用了实验的观察器和运行依赖，不是完整原生测试或服务启动验收。

### 反例和后续条件

- jsoup 移除外部依赖出现 378 条错误，Failsafe 缺平台库也失败，均未用原生 class 掩盖。错目标版本、缺源码、重复归属、无输出、缺 `SourceFile`、排除规则和版本层同名类型分别验证；映射反例只检查分桶或准入，未覆盖全部后续行为。
- 13 项输入变化检查：7 个普通 Java 编辑进入候选；3 个 jsoup 覆盖层文件触发原生层刷新；FreeFair 生成源码、Gradle 配置和混编 Groovy 输入分别识别。这里检查了刷新决定，未实现整套自动刷新恢复。
- 未知编译参数仍属**实验性候选**。WireMock 和最小样本均有 `-XDenableSunApiLintControl`，本次方法编辑与原生对照一致，不等于证明该参数或任意未知选项无害。仍需 POC 3 验证实际产物差异；POC 4–6 要覆盖反向编辑、独立变体、自动刷新、重新 Seed 和产品链路。
