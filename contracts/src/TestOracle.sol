// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./interfaces/IConditionalTokens.sol";

/// @title TestOracle
/// @notice Permissionless testnet oracle for resolving prediction market questions (YES / NO / VOID).
contract TestOracle {
    enum Outcome {
        YES,   // Outcome slot 0 wins: [1, 0]
        NO,    // Outcome slot 1 wins: [0, 1]
        VOID   // Cancelled / invalid market: [1, 1] (equal 50/50 refund)
    }

    event MarketPrepared(bytes32 indexed questionId, bytes32 indexed conditionId, address indexed ctf);
    event MarketResolved(bytes32 indexed questionId, Outcome outcome, uint256[] payouts);

    /// @notice Prepares a binary (2 outcome slots) market condition on the CTF contract.
    /// @param ctf The ConditionalTokens contract instance.
    /// @param questionId Unique identifier for the prediction question.
    /// @return conditionId The computed conditionId on the CTF.
    function prepareMarket(IConditionalTokens ctf, bytes32 questionId) external returns (bytes32 conditionId) {
        ctf.prepareCondition(address(this), questionId, 2);
        conditionId = ctf.getConditionId(address(this), questionId, 2);
        emit MarketPrepared(questionId, conditionId, address(ctf));
    }

    /// @notice Permissionlessly resolves a binary market on the CTF.
    /// @param ctf The ConditionalTokens contract instance.
    /// @param questionId Unique identifier for the prediction question.
    /// @param outcome The resolved outcome: YES, NO, or VOID.
    function resolveBinary(IConditionalTokens ctf, bytes32 questionId, Outcome outcome) external {
        uint256[] memory payouts = new uint256[](2);
        if (outcome == Outcome.YES) {
            payouts[0] = 1;
            payouts[1] = 0;
        } else if (outcome == Outcome.NO) {
            payouts[0] = 0;
            payouts[1] = 1;
        } else if (outcome == Outcome.VOID) {
            payouts[0] = 1;
            payouts[1] = 1;
        }

        ctf.reportPayouts(questionId, payouts);
        emit MarketResolved(questionId, outcome, payouts);
    }

    /// @notice Permissionlessly resolves a multi-outcome or arbitrary payout vector.
    /// @param ctf The ConditionalTokens contract instance.
    /// @param questionId Unique identifier for the prediction question.
    /// @param payouts Payout numerators array.
    function resolveCustom(IConditionalTokens ctf, bytes32 questionId, uint256[] calldata payouts) external {
        require(payouts.length >= 2, "TestOracle: minimum 2 outcomes required");
        ctf.reportPayouts(questionId, payouts);
    }
}
