// Compile les contrats avec solcjs et écrit les artefacts (ABI + bytecode).
// Usage : npm i solc@0.8.24 && node scripts/compiler.mjs
import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const solc = require("solc");

const racine = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const cibles = [
  ["contracts/Simulateur.sol", "Simulateur", "gachette/artefacts/simulateur.json"],
  ["contracts/test/JetonTest.sol", "JetonTest", "tests/artefacts/jeton_test.json"],
];

for (const [source, nom, sortie] of cibles) {
  const entree = {
    language: "Solidity",
    sources: { [source]: { content: fs.readFileSync(path.join(racine, source), "utf8") } },
    settings: {
      optimizer: { enabled: true, runs: 200 },
      viaIR: false,
      evmVersion: "paris", // compatible BNB Chain et anciennes versions d'EVM
      outputSelection: { "*": { "*": ["abi", "evm.bytecode.object", "evm.deployedBytecode.object"] } },
    },
  };
  const res = JSON.parse(solc.compile(JSON.stringify(entree)));
  const erreurs = (res.errors || []).filter((e) => e.severity === "error");
  if (erreurs.length) {
    console.error(erreurs.map((e) => e.formattedMessage).join("\n"));
    process.exit(1);
  }
  const c = res.contracts[source][nom];
  fs.writeFileSync(
    path.join(racine, sortie),
    JSON.stringify(
      {
        nom,
        compilateur: solc.version(),
        abi: c.abi,
        bytecode: "0x" + c.evm.bytecode.object,
        bytecodeDeploye: "0x" + c.evm.deployedBytecode.object,
      },
      null,
      1,
    ),
  );
  console.log(`${nom} -> ${sortie}`);
}
