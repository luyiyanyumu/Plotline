// Match the plain lead paragraph from a language-service hover, with Markdown
// formatting removed. Keep the upstream reference beside the Chinese summary.
export const stdlibApiDocumentation = {
  python: [
    {
      original: 'Object-oriented filesystem paths.',
      symbol: 'pathlib',
      summary: '以对象表示和操作文件系统路径，提供纯路径运算以及读写文件系统的接口。',
      url: 'https://docs.python.org/3.13/library/pathlib.html',
    },
    {
      original: 'Construct a PurePath from one or several strings and or existing PurePath objects. The strings and path objects are combined so as to yield a canonicalized path, which is incorporated into the new PurePath object.',
      symbol: 'pathlib.Path',
      summary: '把字符串或路径对象拼接成一个规范化路径。Path 还提供访问文件系统的方法。',
      url: 'https://docs.python.org/3.13/library/pathlib.html#pathlib.Path',
    },
    {
      original: 'Construct a PurePath from one or several strings and or existing PurePath objects. The strings and path objects are combined so as to yield a canonicalized path, which is incorporated into the new PurePath object.',
      symbol: 'pathlib.PurePath',
      summary: '把字符串或路径对象拼接成一个规范化的 PurePath，构造和路径运算无需访问文件系统。',
      url: 'https://docs.python.org/3.13/library/pathlib.html#pathlib.PurePath',
    },
    {
      original: 'Create a new, empty Counter object. And if given, count elements from an input iterable. Or, initialize the count from another mapping of elements to their counts.',
      symbol: 'collections.Counter',
      summary: '构造计数器。可从可迭代对象统计元素出现次数，也可用已有的元素到计数的映射初始化。',
      url: 'https://docs.python.org/3.13/library/collections.html#collections.Counter',
    },
    {
      original: 'Object for parsing command line strings into Python objects.',
      symbol: 'argparse.ArgumentParser',
      summary: '将命令行参数解析为 Python 对象。',
      url: 'https://docs.python.org/3.13/library/argparse.html#argparse.ArgumentParser',
    },
    {
      original: 'Represent the difference between two datetime objects.',
      symbol: 'datetime.timedelta',
      summary: '表示两个 datetime 对象之间的时间差。',
      url: 'https://docs.python.org/3.13/library/datetime.html#datetime.timedelta',
    },
    {
      original: 'New function with partial application of the given arguments and keywords.',
      symbol: 'functools.partial',
      summary: '预先绑定部分位置参数或关键字参数，生成一个可用其余参数调用的对象。',
      url: 'https://docs.python.org/3.13/library/functools.html#functools.partial',
    },
  ],
  go: [
    {
      original: 'Package strings implements simple functions to manipulate UTF-8 encoded strings.',
      symbol: 'strings',
      summary: '提供查找、分割、替换等用于处理 UTF-8 字符串的函数。',
      url: 'https://pkg.go.dev/strings@go1.27.0',
    },
    {
      original: 'A Builder is used to efficiently build a string using Builder.Write methods. It minimizes memory copying. The zero value is ready to use. Do not copy a non-zero Builder.',
      symbol: 'strings.Builder',
      summary: '通过逐次写入构建字符串，减少内存复制。零值可以直接使用，已使用的 Builder 不可按值复制。',
      url: 'https://pkg.go.dev/strings@go1.27.0#Builder',
    },
    {
      original: 'A Duration represents the elapsed time between two instants as an int64 nanosecond count. The representation limits the largest representable duration to approximately 290 years.',
      symbol: 'time.Duration',
      summary: '以 int64 纳秒数表示两个时刻之间的时长，最大约为 290 年。',
      url: 'https://pkg.go.dev/time@go1.27.0#Duration',
    },
    {
      original: 'A Time represents an instant in time with nanosecond precision.',
      symbol: 'time.Time',
      summary: '表示一个时间点，精度为纳秒。',
      url: 'https://pkg.go.dev/time@go1.27.0#Time',
    },
    {
      original: 'A Mutex is a mutual exclusion lock. The zero value for a Mutex is an unlocked mutex.',
      symbol: 'sync.Mutex',
      summary: '互斥锁，用于保护共享数据。零值处于未加锁状态。',
      url: 'https://pkg.go.dev/sync@go1.27.0#Mutex',
    },
    {
      original: 'A Decoder reads and decodes JSON values from an input stream.',
      symbol: 'encoding/json.Decoder',
      summary: '从输入流读取并解码 JSON 值。',
      url: 'https://pkg.go.dev/encoding/json@go1.27.0#Decoder',
    },
    {
      original: 'A Context carries a deadline, a cancellation signal, and other values across API boundaries.',
      symbol: 'context.Context',
      summary: '在 API 调用之间传递截止时间、取消信号和相关值。',
      url: 'https://pkg.go.dev/context@go1.27.0#Context',
    },
    {
      original: 'Reader is the interface that wraps the basic Read method.',
      symbol: 'io.Reader',
      summary: '读取接口，定义了把字节读入调用方缓冲区的 Read 方法。',
      url: 'https://pkg.go.dev/io@go1.27.0#Reader',
    },
  ],
  rust: [
    {
      original: "A contiguous growable array type, written as Vec<T>, short for 'vector'.",
      symbol: 'std::vec::Vec',
      summary: '连续存储、可增长的动态数组，支持按索引访问元素。',
      url: 'https://doc.rust-lang.org/std/vec/struct.Vec.html',
    },
    {
      original: 'A UTF-8–encoded, growable string.',
      symbol: 'std::string::String',
      summary: '拥有自身内容的 UTF-8 字符串，长度可增长。',
      url: 'https://doc.rust-lang.org/std/string/struct.String.html',
    },
    {
      original: 'An owned, mutable path (akin to String).',
      symbol: 'std::path::PathBuf',
      summary: '拥有自身数据且可以原地修改的文件系统路径。',
      url: 'https://doc.rust-lang.org/std/path/struct.PathBuf.html',
    },
  ],
}
