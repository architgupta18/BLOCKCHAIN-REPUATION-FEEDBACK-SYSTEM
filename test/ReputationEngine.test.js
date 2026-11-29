const { expect } = require("chai");
const { ethers } = require("hardhat");
const { time } = require("@nomicfoundation/hardhat-network-helpers");
const { anyValue } = require("@nomicfoundation/hardhat-chai-matchers/withArgs");

const CONTEXT = ethers.keccak256(ethers.toUtf8Bytes("marketplace-seller"));
const SCALE = 10000n;
const PRIOR = 5000n;
const DAY = 24 * 60 * 60;

function commitHashFor(subject, context, rater, ratingValue, salt) {
  return ethers.keccak256(
    ethers.solidityPacked(
      ["address", "bytes32", "address", "uint256", "bytes32"],
      [subject, context, rater, ratingValue, salt]
    )
  );
}

describe("ReputationEngine", function () {
  let stakeRegistry, identityRegistry, reputationEngine, mockVerifier;
  let owner, subject, rater1, rater2, outsider, issuer, attestor;

  async function registerViaStake(signer) {
    await stakeRegistry.connect(signer).deposit({ value: ethers.parseEther("0.02") });
    await identityRegistry.connect(signer).registerWithStake();
  }

  beforeEach(async function () {
    [owner, subject, rater1, rater2, outsider, issuer, attestor] = await ethers.getSigners();

    const StakeRegistry = await ethers.getContractFactory("StakeRegistry");
    stakeRegistry = await StakeRegistry.deploy(ethers.parseEther("0.01"));
    await stakeRegistry.waitForDeployment();

    const IdentityRegistry = await ethers.getContractFactory("IdentityRegistry");
    identityRegistry = await IdentityRegistry.deploy(await stakeRegistry.getAddress(), issuer.address);
    await identityRegistry.waitForDeployment();

    const MockZKVerifier = await ethers.getContractFactory("MockZKVerifier");
    mockVerifier = await MockZKVerifier.deploy(true);
    await mockVerifier.waitForDeployment();

    const ReputationEngine = await ethers.getContractFactory("ReputationEngine");
    reputationEngine = await ReputationEngine.deploy(
      await identityRegistry.getAddress(),
      await mockVerifier.getAddress(),
      attestor.address,
      DAY,
      DAY
    );
    await reputationEngine.waitForDeployment();

    await registerViaStake(rater1);
    await registerViaStake(rater2);
  });

  describe("commit-reveal flow", function () {
    it("rejects a commit from a non-eligible rater", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(subject.address, CONTEXT, outsider.address, 5, salt);
      await expect(
        reputationEngine.connect(outsider).commitRating(subject.address, CONTEXT, hash)
      ).to.be.revertedWith("ReputationEngine: rater not eligible");
    });

    it("rejects a rater trying to rate themselves", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(rater1.address, CONTEXT, rater1.address, 5, salt);
      await expect(
        reputationEngine.connect(rater1).commitRating(rater1.address, CONTEXT, hash)
      ).to.be.revertedWith("ReputationEngine: cannot rate self");
    });

    it("rejects revealing before the commit window has elapsed", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);

      await expect(
        reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt)
      ).to.be.revertedWith("ReputationEngine: commit window not over yet");
    });

    it("rejects a reveal whose value/salt don't match the commitment", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);
      await time.increase(24 * 60 * 60 + 1);

      await expect(
        reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 4, salt)
      ).to.be.revertedWith("ReputationEngine: hash mismatch");
    });

    it("rejects revealing after the reveal window has expired", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);
      await time.increase(2 * 24 * 60 * 60 + 2 * 24 * 60 * 60); // way past commit+reveal window

      await expect(
        reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt)
      ).to.be.revertedWith("ReputationEngine: reveal window expired");
    });

    it("accepts a valid commit + reveal and sets the first score to the normalized rating", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);
      await time.increase(24 * 60 * 60 + 1);

      await expect(reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt))
        .to.emit(reputationEngine, "RatingRevealed")
        .withArgs(subject.address, CONTEXT, rater1.address, 5, SCALE); // 5/5 stars -> full SCALE

      expect(await reputationEngine.currentScore(subject.address, CONTEXT)).to.equal(SCALE);
      expect(await reputationEngine.ratingCount(subject.address, CONTEXT)).to.equal(1);
    });

    it("rejects revealing the same commitment twice", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);
      await time.increase(24 * 60 * 60 + 1);
      await reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt);

      await expect(
        reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt)
      ).to.be.revertedWith("ReputationEngine: already revealed");
    });

    it("blends a second rating into the running score using the EMA weight", async function () {
      // First rating: 5 stars -> score = SCALE (10000)
      let salt = ethers.encodeBytes32String("salt1");
      let hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);
      await time.increase(24 * 60 * 60 + 1);
      await reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt);

      // Second rating from a different rater: 1 star -> (1-1)/4 = 0
      // newScore = (10000 * (10000-2000) + 0*2000) / 10000 = 8000
      salt = ethers.encodeBytes32String("salt2");
      hash = commitHashFor(subject.address, CONTEXT, rater2.address, 1, salt);
      await reputationEngine.connect(rater2).commitRating(subject.address, CONTEXT, hash);
      await time.increase(24 * 60 * 60 + 1);
      await reputationEngine.connect(rater2).revealRating(subject.address, CONTEXT, 1, salt);

      expect(await reputationEngine.currentScore(subject.address, CONTEXT)).to.equal(8000n);
      expect(await reputationEngine.ratingCount(subject.address, CONTEXT)).to.equal(2);
    });

    it("allows a rater to commit again for the same subject/context after their cycle finishes", async function () {
      let salt = ethers.encodeBytes32String("salt1");
      let hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);
      await time.increase(24 * 60 * 60 + 1);
      await reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt);

      // same rater rates again later
      salt = ethers.encodeBytes32String("salt3");
      hash = commitHashFor(subject.address, CONTEXT, rater1.address, 3, salt);
      await expect(reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash)).to.not.be
        .reverted;
    });
  });

  describe("exponential decay", function () {
    it("decays a stale score when read via currentScore", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);
      await time.increase(24 * 60 * 60 + 1);
      await reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt);

      expect(await reputationEngine.currentScore(subject.address, CONTEXT)).to.equal(SCALE);

      // advance 2 full decay periods (30 days each) with no new ratings
      await time.increase(60 * 24 * 60 * 60 + 1);

      // decay pulls toward the prior (5000): distance 5000 -> 4750 -> 4512
      const decayed = await reputationEngine.currentScore(subject.address, CONTEXT);
      expect(decayed).to.equal(9512n);
      expect(decayed).to.be.lessThan(SCALE);
    });

    it("does not decay a score that was updated within the current period", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);
      await time.increase(24 * 60 * 60 + 1);
      await reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt);

      await time.increase(60 * 60); // only 1 hour, far less than DECAY_PERIOD
      expect(await reputationEngine.currentScore(subject.address, CONTEXT)).to.equal(SCALE);
    });
  });

  describe("ZK-gated reveal path", function () {
    it("rejects the proof path when no verifier is configured", async function () {
      const ReputationEngine = await ethers.getContractFactory("ReputationEngine");
      const engineNoVerifier = await ReputationEngine.deploy(await identityRegistry.getAddress(), ethers.ZeroAddress, attestor.address, DAY, DAY);
      await engineNoVerifier.waitForDeployment();

      await expect(
        engineNoVerifier.revealRatingViaProof(subject.address, CONTEXT, 5, "0x", [])
      ).to.be.revertedWith("ReputationEngine: zk verifier not configured");
    });

    it("rejects an invalid proof (mock verifier returns false)", async function () {
      await mockVerifier.setShouldVerify(false);
      await expect(
        reputationEngine.revealRatingViaProof(subject.address, CONTEXT, 5, "0x", [])
      ).to.be.revertedWith("ReputationEngine: invalid proof");
    });

    it("accepts a rating through the proof path when the mock verifier approves it", async function () {
      await expect(reputationEngine.revealRatingViaProof(subject.address, CONTEXT, 4, "0x", []))
        .to.emit(reputationEngine, "RatingRevealedViaProof")
        .withArgs(subject.address, CONTEXT, 7500n); // 4 stars -> (4-1)/4 = 0.75

      expect(await reputationEngine.currentScore(subject.address, CONTEXT)).to.equal(7500n);
    });
  });

  describe("credential snapshot export", function () {
    it("emits a CredentialIssued event with the current decayed score", async function () {
      const salt = ethers.encodeBytes32String("salt1");
      const hash = commitHashFor(subject.address, CONTEXT, rater1.address, 5, salt);
      await reputationEngine.connect(rater1).commitRating(subject.address, CONTEXT, hash);
      await time.increase(24 * 60 * 60 + 1);
      await reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt);

      await expect(reputationEngine.issueCredentialSnapshot(subject.address, CONTEXT)).to.emit(
        reputationEngine,
        "CredentialIssued"
      );
    });

    it("returns the neutral prior snapshot for a subject with no ratings", async function () {
      const tx = await reputationEngine.issueCredentialSnapshot(subject.address, CONTEXT);
      const receipt = await tx.wait();
      const event = receipt.logs
        .map((l) => {
          try {
            return reputationEngine.interface.parseLog(l);
          } catch {
            return null;
          }
        })
        .find((e) => e && e.name === "CredentialIssued");
      expect(event.args.score).to.equal(PRIOR);
      expect(event.args.ratingCount).to.equal(0n);
    });
  });

  // -------------------------------------------------------------------
  // v2 additions
  // -------------------------------------------------------------------

  async function commitAndWait(rater, value, saltLabel) {
    const salt = ethers.encodeBytes32String(saltLabel);
    const hash = commitHashFor(subject.address, CONTEXT, rater.address, value, salt);
    await reputationEngine.connect(rater).commitRating(subject.address, CONTEXT, hash);
    await time.increase(DAY + 1);
    return salt;
  }

  async function signToken(signer, tokenId, raterAddr) {
    const digest = await reputationEngine.interactionTokenDigest(tokenId, raterAddr, subject.address, CONTEXT);
    return signer.signMessage(ethers.getBytes(digest));
  }

  describe("decay toward the prior (bug fix)", function () {
    it("pulls a low score UP toward 0.5 instead of toward zero", async function () {
      const salt = await commitAndWait(rater1, 1, "low");
      await reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 1, salt);
      expect(await reputationEngine.currentScore(subject.address, CONTEXT)).to.equal(0n);
      await time.increase(60 * DAY + 1);
      expect(await reputationEngine.currentScore(subject.address, CONTEXT)).to.equal(PRIOR - 4512n);
    });

    it("reports the neutral prior for a never-rated subject", async function () {
      expect(await reputationEngine.currentScore(outsider.address, CONTEXT)).to.equal(PRIOR);
    });

    it("never crosses the prior however long the subject is idle", async function () {
      const salt = await commitAndWait(rater1, 5, "hi");
      await reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 5, salt);
      await time.increase(10 * 365 * DAY);
      const s = await reputationEngine.currentScore(subject.address, CONTEXT);
      expect(s).to.be.greaterThan(PRIOR);
    });
  });

  describe("verified-interaction tokens", function () {
    it("records an unverified reveal as EvidenceRecorded(verified=false)", async function () {
      const salt = await commitAndWait(rater1, 4, "u");
      await expect(reputationEngine.connect(rater1).revealRating(subject.address, CONTEXT, 4, salt))
        .to.emit(reputationEngine, "EvidenceRecorded")
        .withArgs(subject.address, CONTEXT, rater1.address, 4, false, ethers.ZeroHash, anyValue);
    });

    it("accepts a reveal carrying a valid attestor token and marks it verified", async function () {
      const salt = await commitAndWait(rater1, 5, "v");
      const tokenId = ethers.id("order-1");
      const sig = await signToken(attestor, tokenId, rater1.address);
      await expect(
        reputationEngine.connect(rater1).revealRatingWithToken(subject.address, CONTEXT, 5, salt, tokenId, sig)
      )
        .to.emit(reputationEngine, "EvidenceRecorded")
        .withArgs(subject.address, CONTEXT, rater1.address, 5, true, tokenId, anyValue);
      expect(await reputationEngine.usedInteractionTokens(tokenId)).to.equal(true);
    });

    it("rejects a token signed by someone other than the attestor", async function () {
      const salt = await commitAndWait(rater1, 5, "bad");
      const tokenId = ethers.id("order-2");
      const sig = await signToken(outsider, tokenId, rater1.address);
      await expect(
        reputationEngine.connect(rater1).revealRatingWithToken(subject.address, CONTEXT, 5, salt, tokenId, sig)
      ).to.be.revertedWith("ReputationEngine: invalid interaction token");
    });

    it("rejects a token issued to a different rater (no stealing tokens)", async function () {
      const salt = await commitAndWait(rater1, 5, "steal");
      const tokenId = ethers.id("order-3");
      const sig = await signToken(attestor, tokenId, rater2.address);
      await expect(
        reputationEngine.connect(rater1).revealRatingWithToken(subject.address, CONTEXT, 5, salt, tokenId, sig)
      ).to.be.revertedWith("ReputationEngine: invalid interaction token");
    });

    it("rejects reusing a token (one interaction = one rating)", async function () {
      const tokenId = ethers.id("order-4");
      let salt = await commitAndWait(rater1, 5, "r1");
      let sig = await signToken(attestor, tokenId, rater1.address);
      await reputationEngine.connect(rater1).revealRatingWithToken(subject.address, CONTEXT, 5, salt, tokenId, sig);

      salt = await commitAndWait(rater1, 5, "r2");
      await expect(
        reputationEngine.connect(rater1).revealRatingWithToken(subject.address, CONTEXT, 5, salt, tokenId, sig)
      ).to.be.revertedWith("ReputationEngine: token already used");
    });

    it("lets the owner rotate the attestor key, invalidating old-key tokens", async function () {
      await reputationEngine.setAttestor(issuer.address);
      const salt = await commitAndWait(rater1, 5, "rot");
      const tokenId = ethers.id("order-5");
      const oldSig = await signToken(attestor, tokenId, rater1.address);
      await expect(
        reputationEngine.connect(rater1).revealRatingWithToken(subject.address, CONTEXT, 5, salt, tokenId, oldSig)
      ).to.be.revertedWith("ReputationEngine: invalid interaction token");
      const newSig = await signToken(issuer, tokenId, rater1.address);
      await expect(
        reputationEngine.connect(rater1).revealRatingWithToken(subject.address, CONTEXT, 5, salt, tokenId, newSig)
      ).to.not.be.reverted;
    });

    it("only the owner can rotate the attestor", async function () {
      await expect(reputationEngine.connect(outsider).setAttestor(outsider.address)).to.be.revertedWith(
        "ReputationEngine: not owner"
      );
    });
  });

  describe("score-root anchoring", function () {
    const ROOT = ethers.id("root-1");

    it("lets an anchorer publish a root and stores it", async function () {
      await expect(reputationEngine.anchorScoreRoot(1, ROOT, 42, "http://api/epochs/1"))
        .to.emit(reputationEngine, "ScoreRootAnchored")
        .withArgs(1, ROOT, 42, "http://api/epochs/1");
      const r = await reputationEngine.scoreRoots(1);
      expect(r.root).to.equal(ROOT);
      expect(await reputationEngine.latestEpoch()).to.equal(1);
    });

    it("requires strictly increasing epochs", async function () {
      await reputationEngine.anchorScoreRoot(2, ROOT, 1, "");
      await expect(reputationEngine.anchorScoreRoot(2, ROOT, 1, "")).to.be.revertedWith(
        "ReputationEngine: epoch must increase"
      );
    });

    it("rejects non-anchorers and empty roots", async function () {
      await expect(reputationEngine.connect(outsider).anchorScoreRoot(1, ROOT, 1, "")).to.be.revertedWith(
        "ReputationEngine: not an anchorer"
      );
      await expect(reputationEngine.anchorScoreRoot(1, ethers.ZeroHash, 1, "")).to.be.revertedWith(
        "ReputationEngine: empty root"
      );
    });

    it("lets the owner authorize another anchorer", async function () {
      await reputationEngine.setAnchorer(outsider.address, true);
      await expect(reputationEngine.connect(outsider).anchorScoreRoot(1, ROOT, 1, "")).to.not.be.reverted;
    });
  });

  describe("credential revocation", function () {
    const CRED = ethers.id("credential-1");

    it("lets a revoker revoke a credential once", async function () {
      expect(await reputationEngine.isCredentialRevoked(CRED)).to.equal(false);
      await expect(reputationEngine.revokeCredential(CRED))
        .to.emit(reputationEngine, "CredentialRevoked")
        .withArgs(CRED, owner.address);
      expect(await reputationEngine.isCredentialRevoked(CRED)).to.equal(true);
      await expect(reputationEngine.revokeCredential(CRED)).to.be.revertedWith("ReputationEngine: already revoked");
    });

    it("rejects revocation from a non-revoker", async function () {
      await expect(reputationEngine.connect(outsider).revokeCredential(CRED)).to.be.revertedWith(
        "ReputationEngine: not a revoker"
      );
    });
  });
});
