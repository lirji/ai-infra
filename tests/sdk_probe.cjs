const {Client,estimate,checkMigration} = require(process.argv[2])
const {inputs:cases,compatibility} = JSON.parse(require("fs").readFileSync(0,"utf8"))
async function main() {
  const client = new Client(process.argv[3],1,"fixture")
  const cap = (await client.discover()).data.data[0]
  if (estimate(1n,1n,{revision:"a",input:1000001n,output:500000n},3n).nanoUsd!=="5" ||
      checkMigration(cap,{...cap,maxUserBytes:127},[cases[0].request])!=="BLOCKED") throw Error("contract")
  for (const [target,state] of compatibility) {
    if (checkMigration(cap,target,[cases[0].request])!==state ||
        checkMigration(target,cap,[cases[0].request])!==(state==="COMPATIBLE"?state:"UNVERIFIED")) throw Error("migration")
  }
  for (const {id,request} of cases) {
    try {
      const result = id==="lookup" ? await client.lookup("lost") :
        await client.chat(cap,request,id,request.stream?()=>id!=="cancel":undefined)
      console.log(JSON.stringify(result))
    } catch {
      console.log(JSON.stringify({state:"INVALID"}))
    }
  }
}
main().catch(()=>process.exit(1))
