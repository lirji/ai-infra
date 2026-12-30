import {readFileSync} from "node:fs"
import assert from "node:assert/strict"
const read=path=>readFileSync(new URL(path,import.meta.url),"utf8")
const css=read("style.css")
for(const key of ["ink","muted","accent","line","gutter","gap","pad","heading","subheading"]){
  assert(css.includes("--"+key+":")&&read("DESIGN.md").includes("--"+key),key)
}
const accent=css.match(/--accent:([^;]+)/)[1]
assert(read("src.tsx").includes('colorPrimary:"'+accent+'"'))
assert(!/#[0-9a-f]{3,8}\b|style=\{/i.test(read("ReleaseReadiness.tsx")))

assert(!/#[0-9a-f]{3,8}\b|style=\{/i.test(read("ImpactReview.tsx")))
