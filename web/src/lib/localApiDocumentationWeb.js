// Match the first prose paragraph returned by the Monaco TypeScript worker, with inline markup removed.
// The English selectors come from TypeScript 5.9.3 lib declarations by Microsoft
// (Apache-2.0). The lib.dom.d.ts comments reference the corresponding MDN pages.
export const webApiDocumentation = [
  {
    original: 'Calls a defined callback function on each element of an array, and returns an array that contains the results.',
    symbol: 'Array.prototype.map',
    summary: '对数组中的每个元素调用给定的回调函数，并把结果收集成一个新数组。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Reference/Global_Objects/Array/map',
  },
  {
    original: 'Returns the elements of an array that meet the condition specified in a callback function.',
    symbol: 'Array.prototype.filter',
    summary: '返回由满足回调函数所设条件的元素组成的新数组。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Reference/Global_Objects/Array/filter',
  },
  {
    original: 'Calls the specified callback function for all the elements in an array. The return value of the callback function is the accumulated result, and is provided as an argument in the next call to the callback function.',
    symbol: 'Array.prototype.reduce',
    summary: '依次用回调函数处理数组元素。每次调用返回当前累计值，并把它作为参数传给下一次调用。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Reference/Global_Objects/Array/reduce',
  },
  {
    original: 'Returns the value of the first element in the array where predicate is true, and undefined\notherwise.',
    symbol: 'Array.prototype.find',
    summary: '返回数组中第一个满足条件的元素。如果没有匹配项，则返回 undefined。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Reference/Global_Objects/Array/find',
  },
  {
    original: 'Creates a Promise that is resolved with an array of results when all of the provided Promises\nresolve, or rejected when any Promise is rejected.',
    symbol: 'Promise.all',
    summary: '创建一个 Promise。当所有传入的 Promise 都兑现时，它以结果数组兑现。任意一个被拒绝时，它也会被拒绝。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Reference/Global_Objects/Promise/all',
  },
  {
    original: 'Creates a Promise that is resolved with an array of results when all\nof the provided Promises resolve or reject.',
    symbol: 'Promise.allSettled',
    summary: '创建一个 Promise，等所有传入的 Promise 都已兑现或被拒绝后，以记录各项结果的数组兑现。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Reference/Global_Objects/Promise/allSettled',
  },
  {
    original: 'Converts a JavaScript value to a JavaScript Object Notation (JSON) string.',
    symbol: 'JSON.stringify',
    summary: '将可序列化的 JavaScript 值转换为 JSON 字符串。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/JavaScript/Reference/Global_Objects/JSON/stringify',
  },
  {
    original: 'The TextEncoder interface takes a stream of code points as input and emits a stream of UTF-8 bytes.',
    symbol: 'TextEncoder',
    summary: '接收 Unicode 码位序列并将其编码为 UTF-8 字节。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/API/TextEncoder',
  },
  {
    original: 'The URL interface is used to parse, construct, normalize, and encode URL.',
    symbol: 'URL',
    summary: '用于解析、构建、规范化和编码 URL。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/API/URL',
  },
  {
    original: 'The URLSearchParams interface defines utility methods to work with the query string of a URL.',
    symbol: 'URLSearchParams',
    summary: '提供处理 URL 查询字符串的方法，可以读取或修改查询参数。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/API/URLSearchParams',
  },
  {
    original: 'The AbortController interface represents a controller object that allows you to abort one or more Web requests as and when desired.',
    symbol: 'AbortController',
    summary: '控制一个或多个 Web 请求，使它们可以在需要时中止。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/API/AbortController',
  },
  {
    original: 'The FormData interface provides a way to construct a set of key/value pairs representing form fields and their values, which can be sent using the Window/fetch, XMLHttpRequest.send() or navigator.sendBeacon() methods.',
    symbol: 'FormData',
    summary: '将表单字段及其值组织为键值对，可通过 fetch()、XMLHttpRequest.send() 或 navigator.sendBeacon() 发送。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/API/FormData',
  },
  {
    original: 'The Headers interface of the Fetch API allows you to perform various actions on HTTP request and response headers.',
    symbol: 'Headers',
    summary: 'Fetch API 中用于读写 HTTP 请求标头和响应标头的接口。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/API/Headers',
  },
  {
    original: 'The Request interface of the Fetch API represents a resource request.',
    symbol: 'Request',
    summary: 'Fetch API 中表示资源请求的接口。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/API/Request',
  },
  {
    original: 'The Response interface of the Fetch API represents the response to a request.',
    symbol: 'Response',
    summary: 'Fetch API 中表示请求响应的接口。',
    url: 'https://developer.mozilla.org/zh-CN/docs/Web/API/Response',
  },
]
