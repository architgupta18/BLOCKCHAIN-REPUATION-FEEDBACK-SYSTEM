require("@nomicfoundation/hardhat-toolbox");
require("dotenv").config();
const { subtask } = require("hardhat/config");
const { TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD } = require("hardhat/builtin-tasks/task-names");

// Offline fallback: set USE_SOLCJS=1 to compile with the bundled `solc` npm
// package instead of downloading the native compiler (useful on networks
// that block binaries.soliditylang.org).
if (process.env.USE_SOLCJS === "1") {
  subtask(TASK_COMPILE_SOLIDITY_GET_SOLC_BUILD, async (args, hre, runSuper) => {
    if (args.solcVersion === "0.8.26") {
      const compilerPath = require.resolve("solc/soljson.js");
      return { compilerPath, isSolcJs: true, version: args.solcVersion, longVersion: "0.8.26+commit.8a97fa7a" };
    }
    return runSuper();
  });
}

/**
 * Hardhat configuration for the ChainTrust reputation system.
 *
 * Network notes:
 * - `hardhat`: in-process network used for the full automated test suite.
 * - `sepolia`: included to match the project report's stated deployment
 *   target (Ethereum Sepolia testnet). It is only usable if SEPOLIA_RPC_URL
 *   and PRIVATE_KEY are supplied as environment variables; no real deployment
 *   has been made from this repository, so no live contract addresses exist
 *   yet. See README.md "Status" section.
 */
module.exports = {
  solidity: {
    version: "0.8.26",
    settings: {
      optimizer: {
        enabled: true,
        runs: 200,
      },
      evmVersion: "cancun",
    },
  },
  networks: {
    hardhat: {},
    sepolia: {
      url: process.env.SEPOLIA_RPC_URL || "",
      accounts: process.env.PRIVATE_KEY ? [process.env.PRIVATE_KEY] : [],
    },
  },
};
