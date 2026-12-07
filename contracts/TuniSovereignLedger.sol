// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

contract TuniSovereignLedger {
    struct VerifiedSettlement {
        bytes32 zkCommitmentHash;
        string governorate;
        string agentThreadId;
        uint256 allocatedUnits;
        uint256 maxQuotaUnits;
        uint256 timestamp;
        address verifierAgent;
    }

    mapping(bytes32 => VerifiedSettlement) public settlements;
    bytes32[] public settlementHashes;

    event SettlementAnchored(
        bytes32 indexed zkCommitmentHash,
        string governorate,
        string agentThreadId,
        uint256 allocatedUnits,
        uint256 timestamp
    );

    function anchorZKSettlement(
        bytes32 _zkCommitmentHash,
        string calldata _governorate,
        string calldata _agentThreadId,
        uint256 _allocatedUnits,
        uint256 _maxQuotaUnits
    ) external {
        require(_allocatedUnits <= _maxQuotaUnits, "Quota breach rejected by smart contract");
        require(settlements[_zkCommitmentHash].timestamp == 0, "Commitment already anchored");

        settlements[_zkCommitmentHash] = VerifiedSettlement({
            zkCommitmentHash: _zkCommitmentHash,
            governorate: _governorate,
            agentThreadId: _agentThreadId,
            allocatedUnits: _allocatedUnits,
            maxQuotaUnits: _maxQuotaUnits,
            timestamp: block.timestamp,
            verifierAgent: msg.sender
        });
        settlementHashes.push(_zkCommitmentHash);
        emit SettlementAnchored(_zkCommitmentHash, _governorate, _agentThreadId, _allocatedUnits, block.timestamp);
    }

    /// @notice Selective disclosure. An auditor reveals the private witness in a read-only call (eth_call,
    ///         nothing is written) and the contract recomputes the commitment ON-CHAIN with the SHA-256
    ///         precompile. Returns true only if: (1) the commitment was anchored, (2) the revealed values
    ///         match the public inputs stored at anchoring, and (3) allocated <= maxQuota <= reading, i.e.
    ///         the claimed green energy never exceeded the metered generation.
    function verifyDisclosure(
        bytes32 _zkCommitmentHash,
        string calldata _nodeId,
        uint256 _reading,
        uint256 _allocatedUnits,
        uint256 _maxQuotaUnits,
        string calldata _agentThreadId,
        bytes32 _salt
    ) external view returns (bool) {
        VerifiedSettlement storage s = settlements[_zkCommitmentHash];
        if (s.timestamp == 0) return false;
        if (_allocatedUnits != s.allocatedUnits || _maxQuotaUnits != s.maxQuotaUnits) return false;
        if (keccak256(bytes(_agentThreadId)) != keccak256(bytes(s.agentThreadId))) return false;
        if (_allocatedUnits > _maxQuotaUnits || _maxQuotaUnits > _reading) return false;
        return sha256(abi.encodePacked(
            sha256(bytes(_nodeId)), _reading, _allocatedUnits, _maxQuotaUnits,
            sha256(bytes(_agentThreadId)), _salt
        )) == _zkCommitmentHash;
    }
}
