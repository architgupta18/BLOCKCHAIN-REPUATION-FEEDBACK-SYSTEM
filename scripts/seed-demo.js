const { ethers, network } = require("hardhat");
const fs = require("fs");
const path = require("path");

/**
 * Fills a LOCAL chain with realistic demo activity so the web app has
 * something to show:
 *   - 24 generated buyer wallets register, some with a stake, some with an
 *     issuer credential (Hardhat accounts #2-#9 are left untouched so you can
 *     try registering and rating yourself from the web app)
 *   - they rate the 5 demo vendors (accounts #10-#14) over two rounds,
 *     mostly with confirmed-order tokens, through real commit-reveal
 *   - 5 fake accounts (#15-#19) with minimum stakes try to boost the weakest
 *     vendor with unverified 5-star ratings, which the engine should resist
 *
 * Signs tokens and credentials with account #0, which the local deploy makes
 * the backend/attestor/issuer. Usage: npx hardhat run scripts/seed-demo.js --network localhost
 */
async function main() {
  const { chainId } = await ethers.provider.getNetwork();
  if (Number(chainId) !== 31337) throw new Error("seed-demo only runs on the local Hardhat chain");
  const dep = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "deployments", "31337.json")));
  const signers = await ethers.getSigners();
  const backend = signers[0];
  const C = {};
  for (const [name, info] of Object.entries(dep.contracts)) C[name] = new ethers.Contract(info.address, info.abi, backend);
  const ctx = ethers.keccak256(ethers.toUtf8Bytes("food-vendor"));
  const commitWindow = Number(dep.params.commitWindow);

  const vendors = signers.slice(10, 15).map((s) => s.address);
  // latent quality (0..1) of each vendor; buyers' stars are noisy around it
  const quality = [0.85, 0.7, 0.92, 0.3, 0.6];
  const buyers = [];
  for (let i = 0; i < 24; i++) {
    const wallet = ethers.HDNodeWallet.fromPhrase(
      "test test test test test test test test test test test junk", undefined, `m/44'/60'/1'/0/${i}`
    ).connect(ethers.provider);
    await network.provider.send("hardhat_setBalance", [wallet.address, "0x56BC75E2D63100000"]); // 100 ETH
    buyers.push(wallet);
  }
  const sybils = signers.slice(15, 20);
  let seed = 42;
  const rand = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
  const starsFor = (q) => Math.min(5, Math.max(1, Math.round(1 + 4 * (q + (rand() - 0.5) * 0.3))));

  const mine = async (secs) => {
    await network.provider.send("evm_increaseTime", [secs]);
    await network.provider.send("evm_mine", []);
  };

  // --- identities ---
  for (const [i, b] of buyers.entries()) {
    if ((await C.IdentityRegistry.statusOf(b.address)) !== 0n) continue;
    if (i % 3 === 2) {
      const block = await ethers.provider.getBlock("latest");
      const expiry = block.timestamp + 3600;
      const digest = ethers.solidityPackedKeccak256(
        ["address", "uint256", "address", "uint256"],
        [b.address, expiry, dep.contracts.IdentityRegistry.address, chainId]
      );
      const sig = await backend.signMessage(ethers.getBytes(digest));
      await (await C.IdentityRegistry.connect(b).registerWithCredential(expiry, sig)).wait();
    } else {
      const amount = ["0.02", "0.05", "0.2", "0.01"][i % 4];
      await (await C.StakeRegistry.connect(b).deposit({ value: ethers.parseEther(amount) })).wait();
      await (await C.IdentityRegistry.connect(b).registerWithStake()).wait();
    }
  }
  for (const s of sybils) {
    if ((await C.IdentityRegistry.statusOf(s.address)) !== 0n) continue;
    await (await C.StakeRegistry.connect(s).deposit({ value: ethers.parseEther("0.01") })).wait();
    await (await C.IdentityRegistry.connect(s).registerWithStake()).wait();
  }
  console.log("Registered", buyers.length, "buyers and", sybils.length, "fake accounts");

  const rate = async (rater, vendorIdx, stars, verified) => {
    const subject = vendors[vendorIdx];
    const salt = ethers.hexlify(ethers.randomBytes(32));
    const hash = ethers.solidityPackedKeccak256(
      ["address", "bytes32", "address", "uint256", "bytes32"], [subject, ctx, rater.address, stars, salt]);
    await (await C.ReputationEngine.connect(rater).commitRating(subject, ctx, hash)).wait();
    let token = null;
    if (verified) {
      const tokenId = ethers.keccak256(ethers.toUtf8Bytes(`seed:${rater.address}:${subject}:${salt}`));
      const digest = await C.ReputationEngine.interactionTokenDigest(tokenId, rater.address, subject, ctx);
      token = { tokenId, sig: await backend.signMessage(ethers.getBytes(digest)) };
    }
    return { rater, subject, stars, salt, token };
  };
  const revealAll = async (pending) => {
    await mine(commitWindow + 1);
    for (const p of pending) {
      const eng = C.ReputationEngine.connect(p.rater);
      if (p.token) await (await eng.revealRatingWithToken(p.subject, ctx, p.stars, p.salt, p.token.tokenId, p.token.sig)).wait();
      else await (await eng.revealRating(p.subject, ctx, p.stars, p.salt)).wait();
    }
  };

  // --- two rounds of honest ratings, ten days apart ---
  for (let round = 0; round < 2; round++) {
    const pending = [];
    for (const [i, b] of buyers.entries()) {
      for (let v = 0; v < vendors.length; v++) {
        if ((i + v + round) % 4 === 0) continue; // not everyone visits every stall
        pending.push(await rate(b, v, starsFor(quality[v]), rand() < 0.85));
      }
    }
    await revealAll(pending);
    console.log(`Round ${round + 1}: revealed ${pending.length} ratings`);
    await mine(10 * 86400);
  }

  // --- fake-account boost on the weakest vendor (index 3) ---
  const fake = [];
  for (const s of sybils) fake.push(await rate(s, 3, 5, false));
  await revealAll(fake);
  console.log(`Fake accounts revealed ${fake.length} unverified 5-star ratings for vendor #3`);
  console.log("Done. The backend will index this and anchor the next epoch automatically.");
}

main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
