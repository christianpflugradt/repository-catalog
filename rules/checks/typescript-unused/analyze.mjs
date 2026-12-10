import { createRequire } from 'node:module'
import { relative, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const [, , binary, mode] = process.argv
// Read stdin before the long analysis: the writer's pipe breaks the later synchronous read once the list exceeds the pipe buffer.
const chunks = []
for await (const chunk of process.stdin) chunks.push(chunk)
const sources = JSON.parse(Buffer.concat(chunks).toString('utf8'))
const sessionModule = pathToFileURL(createRequire(binary).resolve('knip/session'))
const { createOptions, getIssuePrefix } = await import(sessionModule)
// Knip's reporter exposes a file count. Its analysis session also exposes file identities and entry points.
const { run } = await import(new URL('../run.js', sessionModule))
const options = await createOptions({
  isSession: true,
  args: { config: 'knip.jsonc', 'no-progress': true, production: mode === 'production' },
  workspace: ['.'],
})
const { results, session } = await run(options)
if (results.hasConfigLoadErrors) throw new Error('Knip configuration failed to load')

const graph = session.getGraph()
const analyzed = file => graph.get(file)?.internalImportCache !== undefined
const cwd = options.cwd
const findings = Object.entries(results.issues).flatMap(([type, files]) =>
  Object.values(files).flatMap(symbols =>
    Object.values(symbols).map(({ filePath, line, symbol }) => {
      const location = line ? `${relative(cwd, filePath)}:${line}` : relative(cwd, filePath)
      return `${location}: ${getIssuePrefix(type)}${symbol ? ` (${symbol})` : ''}`
    }),
  ),
)
console.log(JSON.stringify({
  entry: [...session.getEntryPaths()].some(analyzed),
  tracked: sources.some(path => analyzed(resolve(cwd, path))),
  findings,
}))
