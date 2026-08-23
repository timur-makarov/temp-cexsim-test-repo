// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "../src/MakarCoin.sol";
import "../src/ConditionalTokens.sol";
import "../src/TestOracle.sol";
import "../src/CTFExchange.sol";
import "../src/aa/EntryPoint.sol";
import "../src/aa/SimpleAccountFactory.sol";
import "../src/aa/SimpleAccount.sol";

interface Vm {
    function sign(
        uint256 privateKey,
        bytes32 digest
    ) external pure returns (uint8 v, bytes32 r, bytes32 s);

    function addr(uint256 privateKey) external pure returns (address);

    function prank(address) external;

    function startPrank(address) external;

    function stopPrank() external;

    function warp(uint256) external;
}

contract CTFExchangeTest {
    Vm constant vm =
        Vm(address(uint160(uint256(keccak256("hevm cheat code")))));

    MakarCoin collateral;
    ConditionalTokens ctf;
    TestOracle oracle;
    CTFExchange exchange;
    EntryPoint entryPoint;
    SimpleAccountFactory factory;

    address operator = address(this);
    uint256 alicePrivateKey = 0xA11CE;
    address alice;

    uint256 bobPrivateKey = 0xB0B;
    address bob;

    bytes32 questionId = keccak256("will-eth-hit-5k-in-2026");
    bytes32 conditionId;
    uint256 posIdYes;
    uint256 posIdNo;

    function setUp() public {
        alice = vm.addr(alicePrivateKey);
        bob = vm.addr(bobPrivateKey);

        collateral = new MakarCoin("MakarCoin", "MKR");
        ctf = new ConditionalTokens();
        oracle = new TestOracle();
        exchange = new CTFExchange(collateral, ctf, operator);
        entryPoint = new EntryPoint();
        factory = new SimpleAccountFactory(entryPoint);

        // 1. Prepare Market
        conditionId = oracle.prepareMarket(ctf, questionId);
        bytes32 collYes = ctf.getCollectionId(bytes32(0), conditionId, 1);
        bytes32 collNo = ctf.getCollectionId(bytes32(0), conditionId, 2);
        posIdYes = ctf.getPositionId(collateral, collYes);
        posIdNo = ctf.getPositionId(collateral, collNo);

        // 2. Fund Alice and Bob with MakarCoins
        collateral.mint(alice, 1000 * 10 ** 18);
        collateral.mint(bob, 1000 * 10 ** 18);
    }

    function test_EndToEndSplitTradeAndRedeem() public {
        uint256 splitAmount = 100 * 10 ** 18;

        // 1. Operator splits 100 MKR into 100 YES + 100 NO tokens
        collateral.approve(address(ctf), splitAmount);
        uint256[] memory partition = new uint256[](2);
        partition[0] = 1;
        partition[1] = 2;
        ctf.splitPosition(
            collateral,
            bytes32(0),
            conditionId,
            partition,
            splitAmount
        );

        // 2. Transfer 100 YES tokens to Alice
        ctf.safeTransferFrom(address(this), alice, posIdYes, splitAmount, "");
        require(
            ctf.balanceOf(alice, posIdYes) == splitAmount,
            "Alice has 100 YES tokens"
        );

        // 3. Oracle resolves market to YES
        oracle.resolveBinary(ctf, questionId, TestOracle.Outcome.YES);
        require(
            ctf.payoutDenominator(conditionId) == 1,
            "Resolved with denominator 1"
        );
        require(ctf.payoutNumerators(conditionId, 0) == 1, "YES payout is 1");

        uint256 aliceMkrBefore = collateral.balanceOf(alice);

        // 4. Operator/Relayer or Alice calls redeemPositionsFor
        uint256[] memory indexSets = new uint256[](2);
        indexSets[0] = 1;
        indexSets[1] = 2;
        vm.prank(alice);
        ctf.redeemPositionsFor(
            collateral,
            bytes32(0),
            conditionId,
            indexSets,
            alice
        );

        // 5. Verify Alice's YES tokens are burned and Alice received 100 MKR collateral
        require(
            ctf.balanceOf(alice, posIdYes) == 0,
            "Alice YES tokens burned to 0"
        );
        require(
            collateral.balanceOf(alice) == aliceMkrBefore + splitAmount,
            "Alice received 100 MKR collateral payout"
        );
    }

    function test_SmartAccountERC1271OrderValidation() public {
        // Deploy Smart Account for Alice
        SimpleAccount aliceAccount = factory.createAccount(alice, 0);
        require(address(aliceAccount) != address(0), "Account deployed");

        // Construct Buy Order with Smart Account as maker
        CTFExchange.Order memory order = CTFExchange.Order({
            maker: address(aliceAccount),
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 64 * 100, // 64 cents * 100 shares
            takerAmount: 100, // 100 shares
            side: CTFExchange.Side.BUY,
            feeRateBps: 0,
            nonce: 1,
            expiration: block.timestamp + 86400,
            signature: ""
        });

        bytes32 structHash = exchange.hashOrder(order);
        bytes32 digest = exchange.hashTypedDataV4(structHash);

        // Sign digest with Alice's EOA private key
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(alicePrivateKey, digest);
        order.signature = abi.encodePacked(r, s, v);

        (bytes32 orderHash, bool isValid) = exchange.validateOrder(order);
        require(orderHash == digest, "Digest match");
        require(
            isValid,
            "ERC-1271 order must validate successfully for Smart Account maker"
        );
    }

    function test_MatchOrdersWith18Decimals() public {
        // 1. Deploy Smart Accounts
        SimpleAccount aliceAccount = factory.createAccount(alice, 0);
        SimpleAccount bobAccount = factory.createAccount(bob, 0);

        // 2. Fund Bob with 100 MKR, split into 100 YES + 100 NO tokens
        collateral.mint(address(bobAccount), 100 * 10 ** 18);
        collateral.mint(address(aliceAccount), 100 * 10 ** 18);

        // Bob executes splitPosition through Smart Account
        uint256[] memory partition = new uint256[](2);
        partition[0] = 1;
        partition[1] = 2;

        bytes memory splitCall = abi.encodeWithSelector(
            ConditionalTokens.splitPosition.selector,
            address(collateral),
            bytes32(0),
            conditionId,
            partition,
            100 * 10 ** 18
        );
        bytes memory approveCollCall = abi.encodeWithSelector(
            IERC20.approve.selector,
            address(ctf),
            type(uint256).max
        );
        bytes memory approveExchangeCall = abi.encodeWithSelector(
            IERC20.approve.selector,
            address(exchange),
            type(uint256).max
        );
        bytes memory approveCtfExchangeCall = abi.encodeWithSelector(
            ConditionalTokens.setApprovalForAll.selector,
            address(exchange),
            true
        );

        // Bob approves and splits
        vm.prank(bob);
        bobAccount.execute(address(collateral), 0, approveCollCall);
        vm.prank(bob);
        bobAccount.execute(address(ctf), 0, splitCall);
        vm.prank(bob);
        bobAccount.execute(address(ctf), 0, approveCtfExchangeCall);

        // Alice approves exchange to spend collateral
        vm.prank(alice);
        aliceAccount.execute(address(collateral), 0, approveExchangeCall);

        require(
            ctf.balanceOf(address(bobAccount), posIdYes) == 100 * 10 ** 18,
            "Bob has 100 YES"
        );

        // 3. Alice creates 18-decimal BUY order (100 shares @ 60 cents = 60 MKR)
        CTFExchange.Order memory buyOrder = CTFExchange.Order({
            maker: address(aliceAccount),
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 60 * 10 ** 18, // 60 MKR
            takerAmount: 100 * 10 ** 18, // 100 shares
            side: CTFExchange.Side.BUY,
            feeRateBps: 0,
            nonce: 101,
            expiration: block.timestamp + 86400,
            signature: ""
        });
        bytes32 buyDigest = exchange.hashTypedDataV4(
            exchange.hashOrder(buyOrder)
        );
        (uint8 v1, bytes32 r1, bytes32 s1) = vm.sign(
            alicePrivateKey,
            buyDigest
        );
        buyOrder.signature = abi.encodePacked(r1, s1, v1);

        // 4. Bob creates 18-decimal SELL order (100 shares @ 60 cents = 60 MKR)
        CTFExchange.Order memory sellOrder = CTFExchange.Order({
            maker: address(bobAccount),
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 100 * 10 ** 18, // 100 shares
            takerAmount: 60 * 10 ** 18, // 60 MKR
            side: CTFExchange.Side.SELL,
            feeRateBps: 0,
            nonce: 102,
            expiration: block.timestamp + 86400,
            signature: ""
        });
        bytes32 sellDigest = exchange.hashTypedDataV4(
            exchange.hashOrder(sellOrder)
        );
        (uint8 v2, bytes32 r2, bytes32 s2) = vm.sign(bobPrivateKey, sellDigest);
        sellOrder.signature = abi.encodePacked(r2, s2, v2);

        // 5. Operator matches orders
        exchange.matchOrders(buyOrder, sellOrder, 100 * 10 ** 18);

        // Assert atomic swap
        require(
            ctf.balanceOf(address(aliceAccount), posIdYes) == 100 * 10 ** 18,
            "Alice received 100 YES"
        );
        require(
            collateral.balanceOf(address(bobAccount)) == 60 * 10 ** 18,
            "Bob received 60 MKR"
        );
        require(
            collateral.balanceOf(address(aliceAccount)) == 40 * 10 ** 18,
            "Alice spent 60 MKR"
        );
    }

    function test_CancelOrder() public {
        CTFExchange.Order memory order = CTFExchange.Order({
            maker: address(this),
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 5000,
            takerAmount: 100,
            side: CTFExchange.Side.BUY,
            feeRateBps: 0,
            nonce: 42,
            expiration: block.timestamp + 86400,
            signature: ""
        });

        exchange.cancelOrder(42);
        (, bool isValid) = exchange.validateOrder(order);
        require(!isValid, "Cancelled order must be invalid");
    }

    function test_MatchOrders_OperatorSelfMatching() public {
        // Operator provides both sides and matches
        CTFExchange.Order memory buyOrder = CTFExchange.Order({
            maker: operator,
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 64 * 10 ** 18,
            takerAmount: 100 * 10 ** 18,
            side: CTFExchange.Side.BUY,
            feeRateBps: 0,
            nonce: 201,
            expiration: block.timestamp + 86400,
            signature: ""
        });

        CTFExchange.Order memory sellOrder = CTFExchange.Order({
            maker: operator,
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 100 * 10 ** 18,
            takerAmount: 64 * 10 ** 18,
            side: CTFExchange.Side.SELL,
            feeRateBps: 0,
            nonce: 202,
            expiration: block.timestamp + 86400,
            signature: ""
        });

        exchange.matchOrders(buyOrder, sellOrder, 100 * 10 ** 18);
    }

    function test_EOAOrderValidation() public {
        CTFExchange.Order memory order = CTFExchange.Order({
            maker: alice,
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 50 * 10 ** 18,
            takerAmount: 100 * 10 ** 18,
            side: CTFExchange.Side.BUY,
            feeRateBps: 0,
            nonce: 301,
            expiration: block.timestamp + 3600,
            signature: ""
        });

        bytes32 digest = exchange.hashTypedDataV4(exchange.hashOrder(order));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(alicePrivateKey, digest);
        order.signature = abi.encodePacked(r, s, v);

        (bytes32 orderHash, bool isValid) = exchange.validateOrder(order);
        require(isValid, "EOA order with valid signature must be valid");
        require(orderHash == digest, "Order hash must match digest");
    }

    function test_InvalidEOASignature() public {
        CTFExchange.Order memory order = CTFExchange.Order({
            maker: alice,
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 50 * 10 ** 18,
            takerAmount: 100 * 10 ** 18,
            side: CTFExchange.Side.BUY,
            feeRateBps: 0,
            nonce: 302,
            expiration: block.timestamp + 3600,
            signature: ""
        });

        bytes32 digest = exchange.hashTypedDataV4(exchange.hashOrder(order));
        // Bob signs Alice's order (wrong signer)
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(bobPrivateKey, digest);
        order.signature = abi.encodePacked(r, s, v);

        (, bool isValid) = exchange.validateOrder(order);
        require(!isValid, "Order signed by wrong key must be invalid");
    }

    function test_ExpiredOrderValidation() public {
        uint256 exp = block.timestamp + 100;
        CTFExchange.Order memory order = CTFExchange.Order({
            maker: alice,
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 50 * 10 ** 18,
            takerAmount: 100 * 10 ** 18,
            side: CTFExchange.Side.BUY,
            feeRateBps: 0,
            nonce: 303,
            expiration: exp,
            signature: ""
        });

        bytes32 digest = exchange.hashTypedDataV4(exchange.hashOrder(order));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(alicePrivateKey, digest);
        order.signature = abi.encodePacked(r, s, v);

        // Fast forward time past expiration
        vm.warp(exp + 1);

        (, bool isValid) = exchange.validateOrder(order);
        require(!isValid, "Expired order must be invalid");
    }

    function test_ZeroAmountOrderValidation() public {
        CTFExchange.Order memory order = CTFExchange.Order({
            maker: alice,
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 0,
            takerAmount: 100 * 10 ** 18,
            side: CTFExchange.Side.BUY,
            feeRateBps: 0,
            nonce: 304,
            expiration: block.timestamp + 3600,
            signature: ""
        });

        bytes32 digest = exchange.hashTypedDataV4(exchange.hashOrder(order));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(alicePrivateKey, digest);
        order.signature = abi.encodePacked(r, s, v);

        (, bool isValid) = exchange.validateOrder(order);
        require(!isValid, "Order with 0 maker amount must be invalid");
    }

    function test_DirectFillOrderWithEOASignature() public {
        // Operator splits tokens to fund Bob
        uint256 splitAmount = 100 * 10 ** 18;
        collateral.approve(address(ctf), splitAmount);
        uint256[] memory partition = new uint256[](2);
        partition[0] = 1;
        partition[1] = 2;
        ctf.splitPosition(collateral, bytes32(0), conditionId, partition, splitAmount);
        ctf.safeTransferFrom(address(this), bob, posIdYes, splitAmount, "");

        // Alice creates signed BUY order
        CTFExchange.Order memory buyOrder = CTFExchange.Order({
            maker: alice,
            taker: address(0),
            tokenId: posIdYes,
            makerAmount: 60 * 10 ** 18,
            takerAmount: 100 * 10 ** 18,
            side: CTFExchange.Side.BUY,
            feeRateBps: 0,
            nonce: 401,
            expiration: block.timestamp + 3600,
            signature: ""
        });

        bytes32 digest = exchange.hashTypedDataV4(exchange.hashOrder(buyOrder));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(alicePrivateKey, digest);
        buyOrder.signature = abi.encodePacked(r, s, v);

        // Approvals
        vm.prank(alice);
        collateral.approve(address(exchange), type(uint256).max);

        vm.prank(bob);
        ctf.setApprovalForAll(address(exchange), true);

        // Bob fills Alice's order
        vm.prank(bob);
        exchange.fillOrder(buyOrder, 100 * 10 ** 18);

        require(ctf.balanceOf(alice, posIdYes) == 100 * 10 ** 18, "Alice received YES tokens");
        require(collateral.balanceOf(bob) == 1060 * 10 ** 18, "Bob received collateral");
    }
}
