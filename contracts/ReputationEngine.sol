// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "./interfaces/IIdentityRegistry.sol";
import "./interfaces/IZKVerifier.sol";
import "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import "@openzeppelin/contracts/utils/cryptography/MessageHashUtils.sol";

/// @title ReputationEngine (v2)
/// @notice On-chain half of ChainTrust. Implements:
///  1. Commit-reveal rating (value hidden until the reveal window).
///  2. Layer-1 verified-interaction tokens: an application attestor signs a
///     one-time token per real interaction; a rating revealed with a valid
///     token is recorded as "verified" evidence (V_i = 1.0 in the paper's
///     weight formula). Each token can be used exactly once and is bound to
///     the rater, subject and context, so it cannot be replayed or stolen.
///  3. A quick on-chain per-context score (scaled-integer EMA) whose decay
///     now pulls the score toward the neutral prior (0.5) instead of toward
///     zero. This fixes the decay bug described in Section III of the paper:
///     an idle honest user no longer drifts to a "bad" score.
///  4. Evidence events (EvidenceRecorded) carrying everything the off-chain
///     scoring engine needs, so anyone can replay the log and recompute the
///     authoritative evidence-weighted Beta scores.
///  5. Score-root anchoring: per epoch, an authorized anchorer publishes the
///     Merkle root of the off-chain engine's scores. Verification is by
///     recomputation (replay the events, rebuild the tree, compare roots).
///  6. A revocation list for exported score credentials.
///  7. The optional ZK-gated reveal path, still backed only by a mock
///     verifier (see docs/zk-proof-status.md).
contract ReputationEngine {
    using ECDSA for bytes32;
    using MessageHashUtils for bytes32;

    uint256 public constant SCALE = 1e4; // fixed-point scale: SCALE == 1.0
    uint256 public constant PRIOR = SCALE / 2; // neutral prior (Beta(1,1) mean)
    uint256 public constant DEFAULT_WEIGHT = 2000; // w = 0.20 per accepted rating
    uint256 public constant DECAY_PERIOD = 30 days;
    uint256 public constant DECAY_FACTOR_BPS = 9500; // keep 95% of the distance from the prior per period
    uint256 public constant MAX_DECAY_PERIODS = 24; // gas-safety cap (~2 years)

    uint256 public immutable COMMIT_WINDOW;
    uint256 public immutable REVEAL_WINDOW;

    IIdentityRegistry public immutable identityRegistry;
    IZKVerifier public zkVerifier; // address(0) disables the ZK-gated path
    address public owner;
    address public attestor; // signs one-time interaction tokens
    mapping(address => bool) public anchorers; // may publish score roots
    mapping(address => bool) public credentialRevokers;

    struct Commitment {
        bytes32 commitHash;
        uint256 commitTime;
        bool revealed;
    }

    struct ContextScore {
        uint256 score; // 0..SCALE; stars normalized as (stars-1)/4
        uint256 lastUpdate;
        uint256 ratingCount;
    }

    struct ScoreRoot {
        bytes32 root;
        uint256 anchoredAt;
        uint256 lastBlock; // last block whose events were included
        string uri; // where the full score table can be fetched
    }

    mapping(address => mapping(bytes32 => mapping(address => Commitment))) public commitments;
    mapping(address => mapping(bytes32 => ContextScore)) public scores;
    mapping(bytes32 => bool) public usedInteractionTokens;
    mapping(bytes32 => bool) public revokedCredentials;
    mapping(uint256 => ScoreRoot) public scoreRoots;
    uint256 public latestEpoch;

    uint256 public credentialNonceCounter;

    event RatingCommitted(address indexed subject, bytes32 indexed context, address indexed rater, bytes32 commitHash);
    event RatingRevealed(address indexed subject, bytes32 indexed context, address indexed rater, uint256 ratingValue, uint256 newScore);
    event RatingRevealedViaProof(address indexed subject, bytes32 indexed context, uint256 newScore);
    /// @notice Full evidence record consumed by the off-chain scoring engine.
    event EvidenceRecorded(
        address indexed subject,
        bytes32 indexed context,
        address indexed rater,
        uint256 ratingValue,
        bool verified,
        bytes32 tokenId,
        uint256 timestamp
    );
    event CredentialIssued(address indexed subject, bytes32 indexed context, uint256 score, uint256 ratingCount, uint256 timestamp, uint256 credentialNonce);
    event CredentialRevoked(bytes32 indexed credentialId, address indexed by);
    event ScoreRootAnchored(uint256 indexed epoch, bytes32 root, uint256 lastBlock, string uri);
    event ZKVerifierUpdated(address indexed newVerifier);
    event AttestorUpdated(address indexed attestor);
    event AnchorerUpdated(address indexed anchorer, bool allowed);
    event RevokerUpdated(address indexed revoker, bool allowed);

    modifier onlyOwner() {
        require(msg.sender == owner, "ReputationEngine: not owner");
        _;
    }

    constructor(
        address _identityRegistry,
        address _zkVerifier,
        address _attestor,
        uint256 _commitWindow,
        uint256 _revealWindow
    ) {
        require(_commitWindow > 0 && _revealWindow > 0, "ReputationEngine: bad windows");
        owner = msg.sender;
        identityRegistry = IIdentityRegistry(_identityRegistry);
        zkVerifier = IZKVerifier(_zkVerifier);
        attestor = _attestor;
        COMMIT_WINDOW = _commitWindow;
        REVEAL_WINDOW = _revealWindow;
        anchorers[msg.sender] = true;
        credentialRevokers[msg.sender] = true;
    }

    // ---------------------------------------------------------------------
    // Admin
    // ---------------------------------------------------------------------

    function setZKVerifier(address _zkVerifier) external onlyOwner {
        zkVerifier = IZKVerifier(_zkVerifier);
        emit ZKVerifierUpdated(_zkVerifier);
    }

    /// @notice Issuer keys must be rotatable (paper, Section IV-B).
    function setAttestor(address _attestor) external onlyOwner {
        attestor = _attestor;
        emit AttestorUpdated(_attestor);
    }

    function setAnchorer(address who, bool allowed) external onlyOwner {
        anchorers[who] = allowed;
        emit AnchorerUpdated(who, allowed);
    }

    function setCredentialRevoker(address who, bool allowed) external onlyOwner {
        credentialRevokers[who] = allowed;
        emit RevokerUpdated(who, allowed);
    }

    // ---------------------------------------------------------------------
    // Commit-reveal path
    // ---------------------------------------------------------------------

    /// @param commitHash keccak256(abi.encodePacked(subject, context, msg.sender, ratingValue, salt))
    function commitRating(address subject, bytes32 context, bytes32 commitHash) external {
        require(subject != msg.sender, "ReputationEngine: cannot rate self");
        require(identityRegistry.isEligibleRater(msg.sender), "ReputationEngine: rater not eligible");

        Commitment storage c = commitments[subject][context][msg.sender];
        bool previousCycleFinished = c.commitTime == 0 ||
            c.revealed ||
            block.timestamp > c.commitTime + COMMIT_WINDOW + REVEAL_WINDOW;
        require(previousCycleFinished, "ReputationEngine: previous commitment still pending");

        commitments[subject][context][msg.sender] = Commitment({
            commitHash: commitHash,
            commitTime: block.timestamp,
            revealed: false
        });
        emit RatingCommitted(subject, context, msg.sender, commitHash);
    }

    /// @notice Reveal without an interaction token (unverified evidence, V_i = 0.2 off-chain).
    function revealRating(address subject, bytes32 context, uint256 ratingValue, bytes32 salt) external {
        _checkAndMarkReveal(subject, context, ratingValue, salt);
        _finishReveal(subject, context, ratingValue, false, bytes32(0));
    }

    /// @notice Reveal with a one-time interaction token signed by the attestor.
    /// @param tokenId unique token identifier chosen by the attestor
    /// @param tokenSig attestor's EIP-191 signature over
    ///        keccak256(abi.encodePacked(tokenId, rater, subject, context, address(this), block.chainid))
    function revealRatingWithToken(
        address subject,
        bytes32 context,
        uint256 ratingValue,
        bytes32 salt,
        bytes32 tokenId,
        bytes calldata tokenSig
    ) external {
        _checkAndMarkReveal(subject, context, ratingValue, salt);
        require(attestor != address(0), "ReputationEngine: attestor not configured");
        require(!usedInteractionTokens[tokenId], "ReputationEngine: token already used");

        bytes32 digest = interactionTokenDigest(tokenId, msg.sender, subject, context);
        address signer = digest.toEthSignedMessageHash().recover(tokenSig);
        require(signer == attestor, "ReputationEngine: invalid interaction token");

        usedInteractionTokens[tokenId] = true;
        _finishReveal(subject, context, ratingValue, true, tokenId);
    }

    function interactionTokenDigest(bytes32 tokenId, address rater, address subject, bytes32 context)
        public
        view
        returns (bytes32)
    {
        return keccak256(abi.encodePacked(tokenId, rater, subject, context, address(this), block.chainid));
    }

    function _checkAndMarkReveal(address subject, bytes32 context, uint256 ratingValue, bytes32 salt) internal {
        require(ratingValue >= 1 && ratingValue <= 5, "ReputationEngine: rating out of range");

        Commitment storage c = commitments[subject][context][msg.sender];
        require(c.commitTime != 0, "ReputationEngine: no commitment found");
        require(!c.revealed, "ReputationEngine: already revealed");
        require(block.timestamp >= c.commitTime + COMMIT_WINDOW, "ReputationEngine: commit window not over yet");
        require(block.timestamp <= c.commitTime + COMMIT_WINDOW + REVEAL_WINDOW, "ReputationEngine: reveal window expired");

        bytes32 expected = keccak256(abi.encodePacked(subject, context, msg.sender, ratingValue, salt));
        require(expected == c.commitHash, "ReputationEngine: hash mismatch");

        c.revealed = true;
    }

    function _finishReveal(address subject, bytes32 context, uint256 ratingValue, bool verified, bytes32 tokenId) internal {
        uint256 newScore = _applyRating(subject, context, ratingValue);
        emit RatingRevealed(subject, context, msg.sender, ratingValue, newScore);
        emit EvidenceRecorded(subject, context, msg.sender, ratingValue, verified, tokenId, block.timestamp);
    }

    // ---------------------------------------------------------------------
    // ZK-gated path (interface-level only; see contract NatSpec)
    // ---------------------------------------------------------------------

    function revealRatingViaProof(
        address subject,
        bytes32 context,
        uint256 ratingValue,
        bytes calldata proof,
        uint256[] calldata publicSignals
    ) external {
        require(address(zkVerifier) != address(0), "ReputationEngine: zk verifier not configured");
        require(ratingValue >= 1 && ratingValue <= 5, "ReputationEngine: rating out of range");

        bool ok = zkVerifier.verifyRatingProof(proof, publicSignals);
        require(ok, "ReputationEngine: invalid proof");

        uint256 newScore = _applyRating(subject, context, ratingValue);
        emit RatingRevealedViaProof(subject, context, newScore);
    }

    // ---------------------------------------------------------------------
    // Quick on-chain score (scaled-integer EMA, decay toward the prior)
    // ---------------------------------------------------------------------

    function normalize(uint256 ratingValue) public pure returns (uint256) {
        return ((ratingValue - 1) * SCALE) / 4; // (stars-1)/4, paper Section V-A
    }

    function _applyRating(address subject, bytes32 context, uint256 ratingValue) internal returns (uint256) {
        ContextScore storage s = scores[subject][context];
        uint256 ratingScaled = normalize(ratingValue);

        uint256 newScore;
        if (s.ratingCount == 0) {
            newScore = ratingScaled;
        } else {
            uint256 decayed = _decayedScore(s.score, s.lastUpdate);
            newScore = (decayed * (SCALE - DEFAULT_WEIGHT) + ratingScaled * DEFAULT_WEIGHT) / SCALE;
        }

        s.score = newScore;
        s.lastUpdate = block.timestamp;
        s.ratingCount += 1;
        return newScore;
    }

    /// @dev Moves the score toward PRIOR by DECAY_FACTOR_BPS per elapsed
    /// DECAY_PERIOD: score' = prior + (score - prior) * 0.95^periods.
    /// Old evidence therefore loses influence, but "no recent ratings" no
    /// longer looks like "bad ratings" (the v1 bug decayed toward zero).
    function _decayedScore(uint256 rawScore, uint256 lastUpdate) internal view returns (uint256) {
        if (lastUpdate == 0 || block.timestamp <= lastUpdate) {
            return rawScore;
        }
        uint256 periods = (block.timestamp - lastUpdate) / DECAY_PERIOD;
        if (periods == 0) {
            return rawScore;
        }
        if (periods > MAX_DECAY_PERIODS) {
            periods = MAX_DECAY_PERIODS;
        }
        bool above = rawScore >= PRIOR;
        uint256 diff = above ? rawScore - PRIOR : PRIOR - rawScore;
        for (uint256 i = 0; i < periods; i++) {
            diff = (diff * DECAY_FACTOR_BPS) / SCALE;
        }
        return above ? PRIOR + diff : PRIOR - diff;
    }

    /// @notice Current quick score with decay applied as of now. Returns
    /// PRIOR (0.5) for a subject that has never been rated.
    function currentScore(address subject, bytes32 context) public view returns (uint256) {
        ContextScore memory s = scores[subject][context];
        if (s.ratingCount == 0) return PRIOR;
        return _decayedScore(s.score, s.lastUpdate);
    }

    function ratingCount(address subject, bytes32 context) external view returns (uint256) {
        return scores[subject][context].ratingCount;
    }

    // ---------------------------------------------------------------------
    // Score-root anchoring (verification by recomputation)
    // ---------------------------------------------------------------------

    /// @notice Publish the Merkle root of the off-chain engine's scores for
    /// `epoch`. Epochs must strictly increase. Anyone can replay the event
    /// log up to `lastBlock`, recompute the scores with the open engine and
    /// compare against this root.
    function anchorScoreRoot(uint256 epoch, bytes32 root, uint256 lastBlock, string calldata uri) external {
        require(anchorers[msg.sender], "ReputationEngine: not an anchorer");
        require(epoch > latestEpoch, "ReputationEngine: epoch must increase");
        require(root != bytes32(0), "ReputationEngine: empty root");
        scoreRoots[epoch] = ScoreRoot({root: root, anchoredAt: block.timestamp, lastBlock: lastBlock, uri: uri});
        latestEpoch = epoch;
        emit ScoreRootAnchored(epoch, root, lastBlock, uri);
    }

    // ---------------------------------------------------------------------
    // Exportable credentials (on-chain snapshot + revocation list)
    // ---------------------------------------------------------------------

    function issueCredentialSnapshot(address subject, bytes32 context)
        external
        returns (uint256 score, uint256 count, uint256 timestamp, uint256 nonce)
    {
        ContextScore memory s = scores[subject][context];
        score = currentScore(subject, context);
        count = s.ratingCount;
        timestamp = block.timestamp;
        nonce = ++credentialNonceCounter;
        emit CredentialIssued(subject, context, score, count, timestamp, nonce);
    }

    /// @notice Add a credential id (hash of a signed credential payload) to
    /// the revocation list. Verifiers check isCredentialRevoked().
    function revokeCredential(bytes32 credentialId) external {
        require(credentialRevokers[msg.sender], "ReputationEngine: not a revoker");
        require(!revokedCredentials[credentialId], "ReputationEngine: already revoked");
        revokedCredentials[credentialId] = true;
        emit CredentialRevoked(credentialId, msg.sender);
    }

    function isCredentialRevoked(bytes32 credentialId) external view returns (bool) {
        return revokedCredentials[credentialId];
    }
}
