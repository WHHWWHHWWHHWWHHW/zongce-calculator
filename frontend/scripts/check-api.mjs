// 复用 gen:api 的生成器和格式配置，在内存中对比，兼容 Windows 的签出换行。
import { execFileSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import * as prettier from 'prettier'

const require = createRequire(import.meta.url)
const manifest = require.resolve('openapi-typescript/package.json')
const cli = join(dirname(manifest), require(manifest).bin['openapi-typescript'])
const schema = 'src/api/schema.d.ts'
const generated = execFileSync(process.execPath, [cli, '../docs/api/openapi.json'], {
  encoding: 'utf8',
  maxBuffer: 16 * 1024 * 1024,
})
const formatted = await prettier.format(generated, {
  ...(await prettier.resolveConfig(schema)),
  filepath: schema,
})
if (readFileSync(schema, 'utf8').replaceAll('\r\n', '\n') !== formatted.replaceAll('\r\n', '\n')) {
  console.error('src/api/schema.d.ts 与 docs/api/openapi.json 不一致，请运行 pnpm gen:api')
  process.exitCode = 1
} else {
  console.log('API 类型与 OpenAPI 文档一致')
}
