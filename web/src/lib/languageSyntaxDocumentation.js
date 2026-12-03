// Local syntax help, not a symbol resolver or a substitute for LSP types.
// Keyword evidence comes from Monaco's stateful lexical tokenizer, never from
// a word's spelling or its rendered colour alone. Unknown tokenizers fail shut.
import { hoverMarkdownStrings } from './hoverDocumentation.js'

const control = {
  if: '按条件决定是否执行相应分支。',
  else: '指定前面的条件分支不成立时执行的分支。',
  for: '建立循环；循环形式及迭代规则由当前语言语法决定。',
  while: '条件成立时继续执行循环体。',
  return: '结束当前函数的执行，并按声明和语法返回结果。',
  break: '退出当前语言允许退出的循环或分支结构；具体目标由所在语法位置决定。',
  continue: '结束当前循环的本次迭代，继续下一次迭代。',
}
const exceptions = {
  try: '建立异常处理或资源管理结构中的受保护代码块。',
  catch: '处理与此分支匹配的异常。',
  throw: '抛出异常，将控制交给匹配的异常处理程序。',
  finally: '指定离开异常处理结构时执行的清理代码；进程终止等情况仍可能中断执行。',
}
const js = {
  ...control, ...exceptions,
  const: '声明块级作用域绑定，初始化后不能重新赋值；所引用对象的属性仍可修改。',
  let: '声明块级作用域变量，允许在作用域内重新赋值。',
  var: '声明函数作用域或全局作用域变量，不建立 let 所具有的块级作用域。',
  function: '声明函数或建立函数表达式；形参接收调用时传入的值。',
  async: '声明异步函数；调用后返回 Promise，可在函数体中使用 await。',
  await: '等待可等待值完成并取得结果，暂停当前异步求值；通常用于异步函数或模块顶层。',
  class: '声明类，用于定义实例的构造和原型上的成员。',
  extends: '指定类继承的基类。',
  new: '调用可构造对象并创建实例。',
  this: '取得当前调用上下文的 this 值；箭头函数沿用外层的 this。',
  import: '导入模块提供的绑定；import(...) 形式用于动态加载模块。',
  export: '将声明或绑定导出，供其他模块导入。',
  typeof: '取得值的类型标签字符串；对未声明的普通标识符有特殊处理。',
  instanceof: '按构造对象的实例检查规则判断左侧值，通常检查其原型链。',
  switch: '根据表达式的值选择 case 分支。',
  case: '给 switch 指定匹配值与对应分支。',
  default: '指定 switch 默认分支，或模块的默认导出。',
  yield: '在生成器中产出值并暂停执行；yield* 委托给另一个可迭代对象。',
  null: ['空值字面量', '表示显式的空值；与 undefined 是不同的值。'],
  true: ['布尔字面量', '表示布尔值真。'], false: ['布尔字面量', '表示布尔值假。'],
}
const c = {
  ...control,
  struct: '声明结构体，将一组成员组织为一种类型。',
  enum: '声明枚举类型及其命名的枚举常量。',
  typedef: '为现有类型声明别名，不创建独立的新类型。',
  const: '限定对象或所指对象的可修改性；限制作用于声明中 const 所修饰的部分。',
  static: '在不同声明位置表示静态存储期或内部链接等语义，具体作用取决于所在位置。',
  extern: '声明具有外部链接的名字等；是否同时形成定义取决于声明内容。',
  sizeof: '取得类型或表达式结果类型的大小，以字节计；变长数组等情形有额外求值规则。',
  void: '表示无返回值，或用于构成不指定所指对象类型的 void 指针。',
  int: ['基本类型关键字', '声明整数类型；其宽度由实现规定，并满足语言规定的最小范围。'],
  char: ['基本类型关键字', '声明字符整数类型，其大小为一个 C 字节；是否带符号由实现决定。'],
  switch: '依据整数或枚举表达式的值选择分支。',
  case: '指定 switch 的常量分支标签。',
}
const keywords = {
  python: {
    ...control,
    def: '定义函数，指定名称、形参和函数体；执行定义时创建函数对象。',
    async: '与 def、for 或 with 组合，建立异步函数、异步迭代或异步上下文管理语法。',
    await: '在异步函数中等待可等待对象，取得其完成结果；暂停当前协程的执行。',
    class: '执行类定义，创建类对象并将其绑定到名称。',
    import: '加载模块并按导入形式将相应名称绑定到当前命名空间。',
    from: '用于 from ... import 导入；在 raise ... from 中指定异常原因。',
    with: '通过上下文管理器管理代码块的进入和退出，常用于资源清理。',
    as: '为导入项、异常或上下文管理结果等建立相应的绑定名称。',
    try: '建立异常处理结构或配合 finally 指定清理代码。',
    except: '捕获与此分支匹配的异常。',
    finally: exceptions.finally,
    raise: '抛出异常；不带表达式时重新抛出当前正在处理的异常。',
    yield: '产出值并暂停生成器；yield from 将生成委托给另一个可迭代对象。',
    lambda: '创建单表达式匿名函数。',
    pass: '空语句，用作语法要求语句但暂不执行任何操作的位置占位。',
    in: '检查成员关系，也用于 for 及推导式的迭代语法。',
    is: '比较两个引用是否指向同一个对象；值相等通常使用 ==。',
    not: '执行布尔取反，也可与 in 或 is 组合构成否定比较。',
    and: '短路逻辑与；根据真值判断返回其中一个操作数。',
    or: '短路逻辑或；根据真值判断返回其中一个操作数。',
    None: ['空值常量', '表示没有值的单例对象，常用于缺省值和无显式返回值的结果。'],
    True: ['布尔常量', '表示布尔值真。'], False: ['布尔常量', '表示布尔值假。'],
  },
  javascript: js,
  typescript: {
    ...js,
    interface: '声明对象等结构的类型契约；类型信息不会作为对应的运行时对象保留。',
    type: '声明类型别名；类型别名本身不会生成运行时代码。',
    implements: '在类型检查阶段要求类满足指定接口或类型的实例结构。',
    readonly: '在类型检查阶段限制通过此声明进行写入；不代表运行时深度冻结对象。',
    keyof: '在类型位置取得某个类型可用属性键所构成的联合类型。',
    infer: '在条件类型的 extends 部分声明待推断的类型变量。',
    as: '用于类型断言或导入、导出的别名等语法；类型断言不会在运行时转换值。',
    enum: '声明一组命名常量；多数枚举会生成运行时代码，const enum 有专门规则。',
  },
  go: {
    ...control,
    func: '声明函数、方法或函数字面量，指定形参与结果。',
    var: '声明变量；可以显式指定类型，也可根据初始化表达式推断类型。',
    const: '声明编译期常量；常量表达式受 Go 常量规则限制。',
    type: '声明定义类型或类型别名；使用等号的形式表示类型别名。',
    struct: '声明由字段组成的结构体类型。',
    interface: '声明接口类型，用于约束方法集合或在类型约束中表达类型集合。',
    package: '声明当前源文件所属的包。',
    import: '导入其他包，以使用其导出的声明。',
    defer: '推迟函数调用，直到当前函数返回前按后进先出顺序执行；函数值和实参在 defer 执行时先求值并保存。',
    go: '启动新的 goroutine 执行函数调用；函数值和实参先在当前 goroutine 中求值。',
    chan: '声明通道类型，配合发送、接收操作在 goroutine 间传递值。',
    range: '用于 for 的迭代形式，依被迭代对象的种类产生迭代值。',
    select: '等待多个通道通信分支，选择一个可执行的分支。',
    map: '声明键到值的映射类型；键类型必须支持相等比较。',
    fallthrough: '使表达式 switch 继续执行下一个 case 的语句，不重新检查该分支条件。',
  },
  rust: {
    ...control,
    fn: '声明函数，指定参数、返回类型和实现体，或在允许的位置声明函数签名。',
    let: '通过模式建立局部绑定；默认不可重新赋值，可用 mut 声明可变绑定。',
    mut: '使绑定可变，或在借用、指针等语法中声明相应的可变访问。',
    impl: '为类型实现固有方法，或为类型实现 trait。',
    trait: '声明类型可以实现的共享行为与关联项。',
    struct: '声明结构体类型，可具有命名字段、元组字段或无字段形式。',
    enum: '声明由多个变体组成的枚举；变体可以携带不同的数据。',
    match: '按模式匹配值并执行分支；分支必须覆盖可能的情况。',
    use: '把路径对应的名称引入当前作用域。',
    pub: '指定项的可见性；pub(...) 可进一步限定可见范围。',
    async: '建立异步函数或异步块，产生需被轮询才能推进的 Future。',
    await: '在异步上下文中轮询 Future，未就绪时暂停当前异步计算。',
    move: '让闭包或异步块按值捕获使用的外部变量；Copy 类型可能发生复制。',
    ref: '在模式中通过引用绑定被匹配的值。',
    unsafe: '标记允许执行特定不安全操作的块，或声明需要额外安全约定的项。',
    const: '声明编译期常量，或在允许的位置限定常量求值语义。',
  },
  c,
  cpp: {
    ...c, ...exceptions,
    class: '声明类类型，其成员默认具有 private 访问权限。',
    namespace: '声明命名空间，用于组织声明并避免名称冲突。',
    template: '声明模板，根据类型或其他模板参数生成相应声明。',
    typename: '声明类型模板参数，或将依赖名称标明为类型。',
    auto: '在允许的位置根据初始化值等推导类型；也可用于占位返回类型。',
    constexpr: '允许声明在满足条件时参与常量求值；函数不一定只在编译期执行。',
    new: '创建具有动态存储期的对象等；与数组和定位形式相关的规则依语法而定。',
    delete: '销毁 new 创建的对象并释放对应存储；= delete 形式用于禁用函数。',
    virtual: '声明支持动态派发的成员函数，或指定虚继承。',
    override: '要求成员函数重写基类虚函数，由编译器检查。',
    nullptr: ['空指针字面量', '表示 std::nullptr_t 类型的空指针常量。'],
  },
  csharp: {
    ...control, ...exceptions,
    class: '声明引用类型的类，组织字段、属性、方法等成员。',
    struct: '声明值类型的结构体。',
    interface: '声明可实现的接口契约。',
    namespace: '声明用于组织类型的命名空间。',
    using: '用于导入名称、声明别名，或建立离开作用域时释放资源的语句或声明。',
    var: '让编译器根据初始化表达式推断局部变量类型，并非动态类型。',
    async: '标记异步方法、匿名函数等，允许在其内部使用 await；本身不保证创建新线程。',
    await: '等待可等待操作完成，未完成时可暂停当前异步方法而不阻塞调用线程。',
    public: '声明公开访问权限；实际可访问性也受包含类型等限制。',
    private: '将访问限制在包含该成员的类型内。',
    readonly: '在字段、结构体或成员等位置指定只读限制；含义取决于声明位置。',
    const: '声明编译期常量，必须使用允许的常量表达式初始化。',
    new: '用于创建实例等；在成员声明中也可显式隐藏继承成员。',
    null: ['空值字面量', '表示空引用或可空值的空状态。'],
  },
  php: {
    ...control, ...exceptions,
    function: '定义函数或匿名函数，声明形参和函数体。',
    fn: '定义单表达式箭头函数，外部变量默认按值自动捕获。',
    class: '声明类，用于组织属性、方法和常量。',
    interface: '声明类可以实现的方法等接口契约。',
    trait: '声明可由类复用的方法等成员集合。',
    namespace: '声明命名空间，用于组织名称。',
    use: '用于导入名称、引入 trait，或为闭包显式捕获外部变量。',
    foreach: '遍历数组或可遍历对象，依次取得键和值。',
    echo: '输出一个或多个表达式的字符串表示。',
    require: '加载并执行指定文件；失败会产生 Error。',
    include: '加载并执行指定文件；无法加载时通常发出警告。',
    match: '使用严格相等比较选择表达式分支，不具有 switch 的贯穿行为。',
    yield: '产出值并使函数成为生成器；可与 from 组合委托迭代。',
    new: '创建类的实例。',
    null: ['空值字面量', '表示没有值的 null。'],
  },
  ruby: {
    ...control,
    def: '定义实例方法或单例方法，具体接收者由声明形式决定。',
    class: '定义或重新打开一个类。',
    module: '定义或重新打开模块，用于名称组织和混入。',
    end: '结束 def、class、module、条件、循环或块等结构。',
    do: '开始循环体或 do ... end 代码块，具体语义取决于语法位置。',
    unless: '条件为假时执行对应分支，与 if 的条件方向相反。',
    begin: '建立可配合 rescue、ensure 的代码块等结构。',
    rescue: '捕获指定异常；不指定类型时通常捕获 StandardError。',
    ensure: '在离开异常处理结构时执行清理代码。',
    yield: '调用传给当前方法的代码块，并向该块传入参数。',
    nil: ['空值字面量', '表示 NilClass 的唯一实例，在条件判断中为假。'],
    true: ['布尔字面量', '表示真值 true。'], false: ['布尔字面量', '表示假值 false。'],
  },
  kotlin: {
    ...control, ...exceptions,
    fun: '声明函数，指定参数、返回类型和实现。',
    val: '声明不可重新赋值的只读变量或属性；引用对象本身仍可能可变。',
    var: '声明允许重新赋值的变量或具有可写访问器的属性。',
    class: '声明类；类与成员默认是 final，继承通常需显式开放。',
    interface: '声明接口，可包含抽象成员和部分默认实现。',
    object: '用于对象声明、对象表达式或伴生对象等语法。',
    when: '根据条件或匹配情况选择分支，可作为表达式返回值。',
    is: '检查值是否属于指定类型；!is 表示相反检查。',
    as: '进行类型转换；as? 在转换失败时返回 null。',
    null: ['空值字面量', '表示空值，只能赋给允许为空的类型等位置。'],
  },
  swift: {
    ...control, ...exceptions,
    func: '声明函数或方法，指定参数和返回类型。',
    let: '声明不可重新赋值的绑定；若绑定的是类实例，实例的可变属性仍可能改变。',
    var: '声明可变变量或属性。',
    class: '声明引用语义的类类型。',
    struct: '声明值语义的结构体类型。',
    protocol: '声明符合类型应满足的属性、方法等要求。',
    extension: '为已有类型增加符合关系和允许的成员等功能。',
    guard: '要求条件成立，否则进入必须离开当前作用域的 else 分支。',
    defer: '将语句块推迟到离开当前作用域时执行，多个 defer 逆序执行。',
    async: '在函数类型或声明等位置表示异步执行能力。',
    await: '标记可能暂停当前异步任务的调用或操作。',
    nil: ['空值字面量', '表示可选值没有被包装的值，不是普通的空对象。'],
  },
  dart: {
    ...control, ...exceptions,
    var: '声明变量，并可根据初始化表达式推断其类型。',
    final: '声明只能被赋值一次的变量；所引用的对象仍可能可变。',
    const: '声明编译期常量或建立常量对象；与 final 的一次赋值语义不同。',
    class: '声明类，组织实例的状态和行为。',
    extends: '指定类的父类。',
    implements: '要求类实现所指定类型的接口。',
    mixin: '声明可供类复用的混入实现。',
    async: '建立异步函数体，通常返回 Future；async* 形式产生异步流。',
    await: '在异步函数中等待 Future 完成并取得结果。',
    null: ['空值字面量', '表示没有值的 null，可赋值范围受空安全类型规则限制。'],
  },
  lua: {
    ...control,
    local: '声明局部变量或局部函数，作用域受所在语法块限制。',
    function: '定义函数；可以使用声明形式或函数表达式。',
    end: '结束函数、条件、循环或 do 语法块。',
    then: '开始 if 或 elseif 条件成立时执行的分支。',
    elseif: '前面的条件不成立时，检查新的条件。',
    do: '开始语法块，或开始 for、while 的循环体。',
    repeat: '开始先执行循环体、再由 until 检查结束条件的循环。',
    until: '指定 repeat 循环的结束条件，条件为真时退出。',
    and: '短路逻辑与，返回其中一个操作数。',
    or: '短路逻辑或，返回其中一个操作数。',
    not: '根据 Lua 真值规则执行逻辑取反；只有 false 和 nil 为假。',
    nil: ['空值字面量', '表示没有值；将表字段设为 nil 会移除该字段。'],
    true: ['布尔字面量', '表示真值 true。'], false: ['布尔字面量', '表示假值 false。'],
  },
  shell: {
    if: '根据命令的退出状态选择分支，退出状态 0 表示成功。',
    then: '开始 if 或 elif 条件成功时执行的命令列表。',
    elif: '在前面的条件未成功时检查下一个命令条件。',
    else: '指定前面条件均未成功时执行的命令列表。',
    fi: '结束 if 条件结构。',
    for: '对给定的词列表等进行循环，具体形式由所用 shell 支持的语法决定。',
    while: '在条件命令退出状态为 0 时继续循环。',
    until: '在条件命令退出状态不为 0 时继续循环。',
    do: '开始循环的命令列表。',
    done: '结束 for、while 或 until 循环。',
    case: '根据词与模式的匹配结果选择命令分支。',
    esac: '结束 case 模式分支结构。',
  },
  powershell: {
    ...control, ...exceptions,
    function: '定义 PowerShell 函数，组织可重复调用的命令。',
    param: '声明脚本、函数或脚本块的参数。',
    foreach: '逐项遍历集合执行语句块；与管道中的 ForEach-Object 命令不同。',
    switch: '根据输入和匹配规则选择分支，可处理多个输入值。',
    begin: '指定管道处理开始前执行一次的语句块。',
    process: '指定为管道输入执行的处理语句块。',
    end: '指定管道输入处理结束后执行的语句块。',
  },
  sql: {
    select: '选择查询结果中要返回的列或表达式。',
    from: '指定查询读取的表、视图或其他数据源。',
    where: '按条件筛选行，条件为真时保留该行。',
    join: '根据连接规则组合多个数据源的行。',
    on: '指定连接等结构的匹配条件；具体位置受 SQL 方言影响。',
    group: '与 BY 组合，按键把行组织为组以进行分组计算。',
    having: '在分组计算后筛选组。',
    order: '与 BY 组合，指定结果排序方式。',
    insert: '向目标表添加行。',
    update: '修改表中符合条件的行。',
    delete: '删除表中符合条件的行；不带行筛选条件时可能影响所有行。',
    create: '创建数据库对象，例如表、视图或索引。',
    alter: '修改已有数据库对象的定义。',
    null: ['空值关键字', '表示未知或缺失值；应使用 IS NULL 检查，普通 = 比较具有三值逻辑。'],
    distinct: '消除查询结果或聚合输入中重复的值或行，具体范围由所在位置决定。',
    as: '为列或数据源指定别名，也出现在其他方言语法中。',
  },
}

const compare = { '==': '比较两个操作数是否相等；具体比较规则由类型和当前语言决定。', '!=': '比较两个操作数是否不相等；具体比较规则由类型和当前语言决定。' }
const jsOperators = {
  ...compare,
  '=>': '定义箭头函数；箭头函数没有自己的 this，而是沿用外层上下文。',
  '===': '严格相等比较，不为比较目的执行隐式类型转换。',
  '!==': '严格不相等比较，与严格相等比较结果相反。',
  '??': '左侧为 null 或 undefined 时返回右侧，否则返回左侧；0、false 和空字符串不会触发回退。',
  '??=': '仅当左侧为 null 或 undefined 时计算右侧并赋值。',
  '?.': '可选链访问或调用；相应接收值为空值时短路并得到 undefined。',
  '&&': '短路逻辑与，根据真值判断返回其中一个操作数。',
  '||': '短路逻辑或，根据真值判断返回其中一个操作数。',
  '...': '在允许的位置展开可迭代值或对象属性，或声明剩余参数、剩余绑定。',
}
const operators = {
  python: {
    ...compare,
    ':=': '赋值表达式，将值绑定到名称并返回该值；允许出现的位置受语法规则限制。',
    '//': '整除运算，对除法结果向下取整；负数结果也向负无穷方向取整。',
    '**': '在表达式中执行乘方，也用于形参、调用或容器显示中的关键字参数、映射解包语法。',
    '->': '在函数定义中引入返回值类型注解；注解本身不保证运行时类型检查。',
  },
  javascript: jsOperators, typescript: jsOperators,
  go: { ...compare, ':=': '短变量声明，在函数内声明并初始化变量；同一作用域中至少要引入一个非空白的新变量。', '<-': '用于通道发送、接收或声明通道方向；具体含义由所在语法位置决定。' },
  rust: { ...compare, '?': '在允许的返回上下文中传播错误或缺失等提前结束状态；如 Result 的 Err 或 Option 的 None，成功时取出内部值。', '->': '在函数签名等位置引入返回类型。', '=>': '分隔 match 分支模式与分支表达式，也用于宏规则等语法。', '::': '连接路径的组成部分，访问模块、类型或关联项。', '..=': '在范围表达式中包含右端点，也可用于范围模式。', '..': '在范围表达式中排除右端点，也用于模式与结构体更新等语法。' },
  c: { ...compare, '->': '通过指向结构体或联合体对象的指针访问其成员。', '&&': '短路逻辑与，两个操作数均为真时结果为真。', '||': '短路逻辑或，至少一个操作数为真时结果为真。' },
  cpp: { ...compare, '->': '通过指针等访问成员，或在尾置返回类型等语法中使用。', '::': '进行作用域限定，指定命名空间、类型等中的名称。' },
  csharp: { ...compare, '=>': '用于 lambda 表达式或表达式体成员等语法。', '??': '左侧为空时计算并返回右侧，否则返回左侧。', '?.': '接收者为空时短路，否则访问成员；值类型结果通常提升为可空类型。' },
  php: { ...compare, '===': '严格相同比较，要求值和类型均相同。', '!==': '严格不相同比较，与严格相同比较结果相反。', '->': '访问对象成员。', '?->': '空安全成员访问，接收者为 null 时短路并返回 null。', '??': '左侧不存在或为 null 时使用右侧，否则使用左侧。', '=>': '在数组等语法中分隔键和值，也用于箭头函数的表达式。' },
  ruby: { ...compare, '&.': '安全导航，接收者为 nil 时不调用该方法并返回 nil。', '..': '在范围表达式中包含右端点，也有条件中的 flip-flop 等语法用途。', '...': '在范围表达式中排除右端点，也用于参数转发等语法。' },
  kotlin: { ...compare, '?.': '安全调用，接收者为 null 时短路并返回 null。', '?:': 'Elvis 运算符，左侧为 null 时计算并返回右侧。', '!!': '非空断言；值为 null 时抛出异常，否则取得非空值。', '===': '检查两个引用是否指向同一个对象，和 == 的结构相等比较不同。', '->': '分隔 when 分支条件与结果，也用于 lambda 和函数类型等语法。' },
  swift: { '??': '当左侧可选值没有值时使用右侧默认值，否则解包左侧值。', '->': '在函数类型或声明中引入返回类型。', '...': '建立包含两端点的范围等，也用于可变参数声明。', '..<': '建立包含左端点、不包含右端点的范围。' },
  dart: { ...compare, '=>': '使用单个表达式作为函数或 getter 的函数体。', '??': '左侧为 null 时使用右侧，否则使用左侧。', '?.': '空安全访问；接收者为 null 时跳过相应访问。', '??=': '仅当左侧为 null 时计算右侧并赋值。' },
  lua: { '==': compare['=='], '~=': '判断两个值是否不相等。', '..': '连接字符串等值，具体转换及元方法行为遵循 Lua 规则。', '//': '执行向下取整的除法，需要支持该运算符的 Lua 版本。' },
  shell: {}, powershell: {},
  sql: { '<>': '判断两个值是否不相等；涉及 NULL 时遵循 SQL 三值逻辑。', '!=': '许多 SQL 方言支持的不等比较写法，涉及 NULL 时遵循三值逻辑。' },
}

export const supportedSyntaxLanguages = Object.freeze(Object.keys(keywords))
const aliases = { javascriptreact: 'javascript', typescriptreact: 'typescript' }
const labels = { python: 'Python', javascript: 'JavaScript', typescript: 'TypeScript', go: 'Go', rust: 'Rust', c: 'C', cpp: 'C++', csharp: 'C#', php: 'PHP', ruby: 'Ruby', kotlin: 'Kotlin', swift: 'Swift', dart: 'Dart', lua: 'Lua', shell: 'Shell', powershell: 'PowerShell', sql: 'SQL' }
const identifierPart = /[\p{L}\p{N}\p{M}_$]/u
const punctuation = /[!%&*+\-./:<=>?^|~]/
// Include longer punctuators even where no explanation is provided: never show
// == for one character of ===, or >> for part of >>>=.
const punctuators = ['>>>=', '===', '!==', '??=', '&&=', '||=', '**=', '<<=', '>>=', '<=>', '...', '..=', '..<', '?->', '>>>', '=>', '->', '::', ':=', '==', '!=', '<=', '>=', '&&', '||', '??', '?.', '&.', '?:', '!!', '++', '--', '+=', '-=', '*=', '/=', '%=', '&=', '|=', '^=', '**', '//', '<<', '>>', '<-', '<>', '~=', '..']
const literal = value => String(value).replace(/&/g, '&amp;').replace(/[\\`*_{}\[\]()#+\-.!<>|~=:]/g, character => `&#${character.codePointAt(0)};`)
const isCancelled = token => !!token?.isCancellationRequested

function checkedTokens(model, lineNumber, line) {
  const part = model.tokenization
  if (!part || typeof part.hasAccurateTokensForLine !== 'function') return null
  if (!part.hasAccurateTokensForLine(lineNumber)) {
    // forceTokenization can otherwise walk every prior line synchronously.
    if (!part.isCheapToTokenize?.(lineNumber) || line.length >= 2048) return null
    part.forceTokenization?.(lineNumber)
  }
  if (!part.hasTokens || !part.hasAccurateTokensForLine(lineNumber)) return null
  const encoded = part.getLineTokens?.(lineNumber)
  if (!encoded || encoded.getTextLength?.() !== line.length) return null
  // Monaco 0.56 drops lexical type names from encoded tokens. Its state store
  // supplies the *actual* beginning-of-line state for one classic tokenization.
  // No root-state re-tokenization (unsafe for multiline strings/comments), no
  // colour inference. This guarded adapter fails shut on another backend/API.
  const tokenizer = part.tokens?.get?.()?._tokenizer
  const state = tokenizer?.getStartState?.(lineNumber)
  if (!state || typeof tokenizer.tokenizationSupport?.tokenize !== 'function') return null
  const raw = tokenizer.tokenizationSupport.tokenize(line, true, state)?.tokens
  if (!Array.isArray(raw) || !raw.length || raw[0].offset !== 0) return null
  let previous = -1
  for (const item of raw) {
    if (!Number.isInteger(item.offset) || item.offset <= previous || item.offset >= line.length
      || typeof item.type !== 'string' || typeof item.language !== 'string') return null
    previous = item.offset
  }
  return { encoded, raw }
}

function codeEvidence(tokens, start, end, language, word) {
  const { encoded, raw } = tokens
  if (typeof encoded.findTokenIndexAtOffset !== 'function' || typeof encoded.getStandardTokenType !== 'function'
    || typeof encoded.getLanguageId !== 'function' || typeof encoded.getEndOffset !== 'function') return false
  for (let offset = start; offset < end;) {
    const index = encoded.findTokenIndexAtOffset(offset)
    if (encoded.getStandardTokenType(index) !== 0 || encoded.getLanguageId(index) !== language) return false
    const next = encoded.getEndOffset(index)
    if (!Number.isInteger(next) || next <= offset) return false
    offset = next
  }
  let covered = false
  for (let index = 0; index < raw.length; index++) {
    const item = raw[index], next = raw[index + 1]?.offset ?? encoded.getTextLength()
    if (item.offset >= end || next <= start) continue
    if (item.language !== language) return false
    const kind = item.type.split('.')[0]
    if (word ? !['keyword', 'type'].includes(kind) : !['', 'operator', 'delimiter', 'keyword'].includes(kind)) return false
    covered = true
  }
  return covered
}

function candidateAt(line, offset) {
  if (offset >= line.length || /\s/.test(line[offset])) return null
  if (identifierPart.test(line[offset])) {
    let start = offset, end = offset + 1
    while (start > 0 && identifierPart.test(line[start - 1])) start--
    while (end < line.length && identifierPart.test(line[end])) end++
    return end - start <= 64 ? { start, end, name: line.slice(start, end), word: true } : null
  }
  if (!punctuation.test(line[offset])) return null
  let start = offset, end = offset + 1
  while (start > 0 && punctuation.test(line[start - 1]) && offset - start < 64) start--
  while (end < line.length && punctuation.test(line[end]) && end - start < 64) end++
  if (end - start >= 64) return null
  for (let index = start; index < end;) {
    const name = punctuators.find(item => line.startsWith(item, index)) || line[index]
    if (index <= offset && offset < index + name.length) return { start: index, end: index + name.length, name, word: false }
    index += name.length
  }
  return null
}

function permittedWord(line, item, language) {
  const before = line.slice(0, item.start), after = line.slice(item.end)
  // Reserved-looking member names, variable sigils and Rust raw identifiers
  // are identifiers even if a permissive Monarch definition calls them keyword.
  if (/(?:\.|->|::)\s*$/.test(before) || /[$@#]$/.test(before) || /r#$/.test(before)) return false
  if (['javascript', 'typescript'].includes(language)) {
    if (/^\s*:/.test(after) && !['case', 'default'].includes(item.name)) return false
    // Monarch also calls legal object/class method names `return`, `if`, or
    // `typeof` keywords. A parenthesized parameter list followed by a method
    // body does not prove this is the keyword's statement/expression use.
    // Suppress the local aid in that ambiguous shape (including an ordinary
    // if (...) { ... }); the semantic language service can resolve the symbol.
    // This is only a conservative exclusion, not a JavaScript parser.
    if (/^\s*\([^)]*\)\s*(?::\s*[^{}]*)?\{/.test(after)) return false
    if (['const', 'let', 'var'].includes(item.name) && !/^\s+(?:[\p{L}_$]|[\[{])/u.test(after)) return false
    if (item.name === 'async' && !/^\s+(?:function\b|[\p{L}_$][\p{L}\p{N}_$]*\s*=>)|^\s*\([^)]*\)\s*=>/u.test(after)) return false
    if (item.name === 'type' && !/^\s+[\p{L}_$][\p{L}\p{N}_$]*(?:\s*<[^<>]*>)?\s*=/u.test(after)) return false
    if (item.name === 'interface' && !/^\s+[\p{L}_$][\p{L}\p{N}_$]*(?:\s*<[^<>]*>)?\s*(?:\{|extends\b)/u.test(after)) return false
    if (item.name === 'readonly' && !/^\s+(?:[\p{L}_$][\p{L}\p{N}_$]*\s*[?:;=]|\[)/u.test(after)) return false
    if (item.name === 'as' && (!before.trim() || !/^\s+(?:[\p{L}_$]|[({])/u.test(after))) return false
  }
  if (language === 'csharp' && item.name === 'var' && !/^\s+[\p{L}_][\p{L}\p{N}_]*\s*(?:=|;|\bin\b)/u.test(after)) return false
  if (language === 'shell' && !/(?:^|[;|&()])\s*$/.test(before)) return false
  return true
}

export function describeLanguageSyntax({ model, position, token } = {}) {
  if (!model || model.isDisposed?.() || isCancelled(token) || !position) return null
  const modelLanguage = model.getLanguageId?.(), language = aliases[modelLanguage] || modelLanguage
  if (!Object.hasOwn(keywords, language) || !Number.isInteger(position.lineNumber) || position.lineNumber < 1
    || !Number.isInteger(position.column) || position.column < 1) return null
  try {
    if (model.getLineCount && position.lineNumber > model.getLineCount()) return null
    if (model.getLineLength && model.getLineLength(position.lineNumber) > 16384) return null
    const line = model.getLineContent?.(position.lineNumber)
    if (typeof line !== 'string' || !line || line.length > 16384 || position.column > line.length) return null
    const item = candidateAt(line, position.column - 1)
    if (!item) return null
    const name = ['sql', 'powershell', 'php'].includes(language) ? item.name.toLowerCase() : item.name
    const dictionary = item.word ? keywords[language] : operators[language]
    if (!Object.hasOwn(dictionary, name) || item.word && !permittedWord(line, item, language)) return null
    const evidence = checkedTokens(model, position.lineNumber, line)
    if (!evidence || isCancelled(token) || !codeEvidence(evidence, item.start, item.end, modelLanguage, item.word)) return null
    const entry = dictionary[name], [category, purpose] = Array.isArray(entry) ? entry : [item.word ? '关键字' : '运算符', entry]
    const section = { kind: 'markdown', value: `**名称：** ${literal(item.name)}\n\n**语言：** ${labels[language]}\n\n**类别：** ${category}\n\n**作用：** ${purpose}\n\n识别依据：当前语言的词法标记与语法说明。` }
    return { sections: [section], tokenSection: section, contents: hoverMarkdownStrings([section]), originalSections: [],
      symbol: { name: item.name, language: modelLanguage, category, purpose },
      range: { startLineNumber: position.lineNumber, startColumn: item.start + 1, endLineNumber: position.lineNumber, endColumn: item.end + 1 },
      source: `${labels[language]} 语法说明`, localOnly: true }
  } catch { return null }
}
