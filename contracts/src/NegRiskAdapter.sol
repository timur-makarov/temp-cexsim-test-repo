// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./interfaces/IConditionalTokens.sol";
import "./interfaces/IERC20.sol";
import "./interfaces/IERC1155.sol";

/// @title NegRiskAdapter
/// @notice Adapter for multi-outcome mutually exclusive binary markets (Negative Risk) on top of Gnosis CTF.
contract NegRiskAdapter {
    IConditionalTokens public immutable ctf;

    struct MarketGroup {
        bytes32 marketId;
        bytes32[] questionIds;
        bytes32[] conditionIds;
        bool resolved;
    }

    mapping(bytes32 => MarketGroup) public marketGroups;

    event MarketGroupCreated(bytes32 indexed marketId, bytes32[] questionIds, bytes32[] conditionIds);
    event NegRiskSplit(address indexed stakeholder, bytes32 indexed marketId, uint256 amount);
    event NegRiskMerge(address indexed stakeholder, bytes32 indexed marketId, uint256 amount);

    constructor(IConditionalTokens _ctf) {
        ctf = _ctf;
    }

    /// @notice Registers a new NegRisk market group with mutually exclusive question IDs.
    function createMarketGroup(
        bytes32 marketId,
        bytes32[] calldata questionIds,
        address oracle
    ) external returns (bytes32[] memory conditionIds) {
        require(marketGroups[marketId].marketId == bytes32(0), "NegRisk: market already exists");
        require(questionIds.length >= 2, "NegRisk: minimum 2 questions required");

        conditionIds = new bytes32[](questionIds.length);
        for (uint256 i = 0; i < questionIds.length; i++) {
            ctf.prepareCondition(oracle, questionIds[i], 2);
            conditionIds[i] = ctf.getConditionId(oracle, questionIds[i], 2);
        }

        marketGroups[marketId] = MarketGroup({
            marketId: marketId,
            questionIds: questionIds,
            conditionIds: conditionIds,
            resolved: false
        });

        emit MarketGroupCreated(marketId, questionIds, conditionIds);
    }

    /// @notice Splits collateral into YES tokens for all questions in the NegRisk group.
    function splitPositions(
        IERC20 collateralToken,
        bytes32 marketId,
        uint256 amount
    ) external {
        MarketGroup storage group = marketGroups[marketId];
        require(group.marketId != bytes32(0), "NegRisk: market group not found");

        require(
            collateralToken.transferFrom(msg.sender, address(this), amount),
            "NegRisk: collateral transfer failed"
        );
        require(collateralToken.approve(address(ctf), amount), "NegRisk: CTF approve failed");

        uint256[] memory partition = new uint256[](2);
        partition[0] = 1; // YES
        partition[1] = 2; // NO

        for (uint256 i = 0; i < group.conditionIds.length; i++) {
            ctf.splitPosition(collateralToken, bytes32(0), group.conditionIds[i], partition, amount);
            // Transfer the generated outcome tokens to the user
            bytes32 collYes = ctf.getCollectionId(bytes32(0), group.conditionIds[i], 1);
            bytes32 collNo = ctf.getCollectionId(bytes32(0), group.conditionIds[i], 2);
            uint256 posYes = ctf.getPositionId(collateralToken, collYes);
            uint256 posNo = ctf.getPositionId(collateralToken, collNo);

            ctf.safeTransferFrom(address(this), msg.sender, posYes, amount, "");
            ctf.safeTransferFrom(address(this), msg.sender, posNo, amount, "");
        }

        emit NegRiskSplit(msg.sender, marketId, amount);
    }

    /// @notice Merges outcome tokens across all conditions back into collateral.
    function mergePositions(
        IERC20 collateralToken,
        bytes32 marketId,
        uint256 amount
    ) external {
        MarketGroup storage group = marketGroups[marketId];
        require(group.marketId != bytes32(0), "NegRisk: market group not found");

        uint256[] memory partition = new uint256[](2);
        partition[0] = 1; // YES
        partition[1] = 2; // NO

        for (uint256 i = 0; i < group.conditionIds.length; i++) {
            bytes32 collYes = ctf.getCollectionId(bytes32(0), group.conditionIds[i], 1);
            bytes32 collNo = ctf.getCollectionId(bytes32(0), group.conditionIds[i], 2);
            uint256 posYes = ctf.getPositionId(collateralToken, collYes);
            uint256 posNo = ctf.getPositionId(collateralToken, collNo);

            ctf.safeTransferFrom(msg.sender, address(this), posYes, amount, "");
            ctf.safeTransferFrom(msg.sender, address(this), posNo, amount, "");

            ctf.mergePositions(collateralToken, bytes32(0), group.conditionIds[i], partition, amount);
        }

        require(collateralToken.transfer(msg.sender, amount), "NegRisk: collateral refund failed");
        emit NegRiskMerge(msg.sender, marketId, amount);
    }
}
