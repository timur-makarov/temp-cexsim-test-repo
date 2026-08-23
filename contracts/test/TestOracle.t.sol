// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "../src/TestOracle.sol";
import "../src/interfaces/IConditionalTokens.sol";

contract MockCTF is IConditionalTokens {
    mapping(bytes32 => uint256[]) public recordedPayouts;
    mapping(bytes32 => bool) public preparedConditions;

    function prepareCondition(
        address oracle,
        bytes32 questionId,
        uint256 outcomeSlotCount
    ) external override {
        bytes32 conditionId = getConditionId(
            oracle,
            questionId,
            outcomeSlotCount
        );
        preparedConditions[conditionId] = true;
    }

    function reportPayouts(
        bytes32 questionId,
        uint256[] calldata payouts
    ) external override {
        recordedPayouts[questionId] = payouts;
    }

    function splitPosition(
        IERC20,
        bytes32,
        bytes32,
        uint256[] calldata,
        uint256
    ) external override {}

    function mergePositions(
        IERC20,
        bytes32,
        bytes32,
        uint256[] calldata,
        uint256
    ) external override {}

    function redeemPositions(
        IERC20,
        bytes32,
        bytes32,
        uint256[] calldata
    ) external override {}

    function redeemPositionsFor(
        IERC20,
        bytes32,
        bytes32,
        uint256[] calldata,
        address
    ) external override {}

    function getConditionId(
        address oracle,
        bytes32 questionId,
        uint256 outcomeSlotCount
    ) public pure override returns (bytes32) {
        return
            keccak256(abi.encodePacked(oracle, questionId, outcomeSlotCount));
    }

    function getCollectionId(
        bytes32,
        bytes32,
        uint256
    ) external pure override returns (bytes32) {
        return bytes32(0);
    }

    function getPositionId(
        IERC20,
        bytes32
    ) external pure override returns (uint256) {
        return 0;
    }

    function payoutNumerators(
        bytes32,
        uint256
    ) external pure override returns (uint256) {
        return 0;
    }

    function payoutDenominator(
        bytes32
    ) external pure override returns (uint256) {
        return 0;
    }

    // IERC1155 stubs
    function balanceOf(
        address,
        uint256
    ) external pure override returns (uint256) {
        return 0;
    }

    function balanceOfBatch(
        address[] calldata,
        uint256[] calldata
    ) external pure override returns (uint256[] memory) {
        return new uint256[](0);
    }

    function setApprovalForAll(address, bool) external override {}

    function isApprovedForAll(
        address,
        address
    ) external pure override returns (bool) {
        return false;
    }

    function safeTransferFrom(
        address,
        address,
        uint256,
        uint256,
        bytes calldata
    ) external override {}

    function safeBatchTransferFrom(
        address,
        address,
        uint256[] calldata,
        uint256[] calldata,
        bytes calldata
    ) external override {}
}

contract TestOracleTest {
    TestOracle oracle;
    MockCTF mockCtf;

    function setUp() public {
        oracle = new TestOracle();
        mockCtf = new MockCTF();
    }

    function test_PrepareMarket() public {
        bytes32 questionId = keccak256("will-bitcoin-hit-100k-in-2026");
        bytes32 conditionId = oracle.prepareMarket(
            IConditionalTokens(address(mockCtf)),
            questionId
        );

        bytes32 expectedConditionId = mockCtf.getConditionId(
            address(oracle),
            questionId,
            2
        );
        require(
            conditionId == expectedConditionId,
            "Condition ID should match expected hash"
        );
        require(
            mockCtf.preparedConditions(conditionId),
            "Condition should be prepared"
        );
    }

    function test_ResolveYES() public {
        bytes32 questionId = keccak256("will-bitcoin-hit-100k-in-2026");
        oracle.resolveBinary(
            IConditionalTokens(address(mockCtf)),
            questionId,
            TestOracle.Outcome.YES
        );

        uint256 payoutYes = mockCtf.recordedPayouts(questionId, 0);
        uint256 payoutNo = mockCtf.recordedPayouts(questionId, 1);
        require(payoutYes == 1, "YES payout should be 1");
        require(payoutNo == 0, "NO payout should be 0");
    }

    function test_ResolveNO() public {
        bytes32 questionId = keccak256("will-eth-flip-btc");
        oracle.resolveBinary(
            IConditionalTokens(address(mockCtf)),
            questionId,
            TestOracle.Outcome.NO
        );

        uint256 payoutYes = mockCtf.recordedPayouts(questionId, 0);
        uint256 payoutNo = mockCtf.recordedPayouts(questionId, 1);
        require(payoutYes == 0, "YES payout should be 0");
        require(payoutNo == 1, "NO payout should be 1");
    }

    function test_ResolveVOID() public {
        bytes32 questionId = keccak256("cancelled-event");
        oracle.resolveBinary(
            IConditionalTokens(address(mockCtf)),
            questionId,
            TestOracle.Outcome.VOID
        );

        uint256 payoutYes = mockCtf.recordedPayouts(questionId, 0);
        uint256 payoutNo = mockCtf.recordedPayouts(questionId, 1);
        require(payoutYes == 1, "YES payout should be 1 (refund)");
        require(payoutNo == 1, "NO payout should be 1 (refund)");
    }
}
