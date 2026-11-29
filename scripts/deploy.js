const { ethers, artifacts } = require("hardhat");
const fs = require("fs");
const path = require("path");

/**
 * Deploys StakeRegistry, IdentityRegistry, MockZKVerifier and
 * ReputationEngine (v2), wires permissions, and writes addresses + ABIs to
 * deployments/<chainId>.json (read by the backend) and
 * frontend/src/deployment.json (read by the web app).
 *
 * Environment (all optional):
 *   BACKEND_ADDRESS     address of the backend service key. It becomes the
 *                       interaction-token attestor, credential issuer,
 *                       score-root anchorer and credential revoker.
 *                       Default: the deployer.
 *   MIN_STAKE_ETH       minimum identity stake (default 0.01, as in the paper;
 *                       use e.g. 0.001 on Sepolia so faucet ETH goes further)
 *   COMMIT_WINDOW_SEC   commit window (default 86400 = 1 day, as in the paper)
 *   REVEAL_WINDOW_SEC   reveal window (default 86400)
 *
 * Usage:
 *   npx hardhat run scripts/deploy.js --network localhost
 *   npx hardhat run scripts/deploy.js --network sepolia
 */
async function main() {
  const [deployer] = await ethers.getSigners();
  const network = await ethers.provider.getNetwork();
  const chainId = Number(network.chainId);
  console.log(`Deploying to chain ${chainId} with ${deployer.address}`);

  const backend = process.env.BACKEND_ADDRESS || deployer.address;
  const minStake = ethers.parseEther(process.env.MIN_STAKE_ETH || "0.01");
  const commitWindow = Number(process.env.COMMIT_WINDOW_SEC || 86400);
  const revealWindow = Number(process.env.REVEAL_WINDOW_SEC || 86400);

  const StakeRegistry = await ethers.getContractFactory("StakeRegistry");
  const stakeRegistry = await StakeRegistry.deploy(minStake);
  await stakeRegistry.waitForDeployment();

  const IdentityRegistry = await ethers.getContractFactory("IdentityRegistry");
  const identityRegistry = await IdentityRegistry.deploy(await stakeRegistry.getAddress(), backend);
  await identityRegistry.waitForDeployment();
  await (await stakeRegistry.setSlasher(await identityRegistry.getAddress(), true)).wait();

  const MockZKVerifier = await ethers.getContractFactory("MockZKVerifier");
  const mockZKVerifier = await MockZKVerifier.deploy(true);
  await mockZKVerifier.waitForDeployment();

  const ReputationEngine = await ethers.getContractFactory("ReputationEngine");
  const reputationEngine = await ReputationEngine.deploy(
    await identityRegistry.getAddress(),
    await mockZKVerifier.getAddress(),
    backend,
    commitWindow,
    revealWindow
  );
  await reputationEngine.waitForDeployment();
  const deployBlock = (await ethers.provider.getBlockNumber());

  if (backend.toLowerCase() !== deployer.address.toLowerCase()) {
    await (await reputationEngine.setAnchorer(backend, true)).wait();
    await (await reputationEngine.setCredentialRevoker(backend, true)).wait();
  }

  const names = ["StakeRegistry", "IdentityRegistry", "MockZKVerifier", "ReputationEngine"];
  const instances = [stakeRegistry, identityRegistry, mockZKVerifier, reputationEngine];
  const contracts = {};
  for (let i = 0; i < names.length; i++) {
    const art = await artifacts.readArtifact(names[i]);
    contracts[names[i]] = { address: await instances[i].getAddress(), abi: art.abi };
    console.log(`${names[i].padEnd(18)} ${contracts[names[i]].address}`);
  }

  const output = {
    chainId,
    network: network.name,
    deployedAt: new Date().toISOString(),
    deployBlock,
    backend,
    params: {
      minStakeWei: minStake.toString(),
      commitWindow,
      revealWindow,
    },
    contracts,
  };

  const root = path.join(__dirname, "..");
  const outputs = [
    path.join(root, "deployments", `${chainId}.json`),
    path.join(root, "frontend", "src", "deployment.json"),
  ];
  for (const p of outputs) {
    fs.mkdirSync(path.dirname(p), { recursive: true });
    fs.writeFileSync(p, JSON.stringify(output, null, 2));
    console.log("Wrote", path.relative(root, p));
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
