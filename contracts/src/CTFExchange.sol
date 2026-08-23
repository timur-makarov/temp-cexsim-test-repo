// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./interfaces/IConditionalTokens.sol";
import "./interfaces/IERC20.sol";
import "./interfaces/IERC1155.sol";
import "./interfaces/IERC1271.sol";

/// @title CTFExchange
/// @notice Off-chain CLOB settlement contract executing EIP-712 signed orders for Prediction Market outcome tokens.
contract CTFExchange {
    enum Side {
        BUY, // Maker buys outcome tokens (pays collateral, receives tokenId)
        SELL // Maker sells outcome tokens (pays tokenId, receives collateral)
    }

    bytes4 internal constant MAGICVALUE = 0x1626ba7e;

    struct Order {
        address maker;
        address taker; // address(0) allows any taker / operator match
        uint256 tokenId; // ERC-1155 Conditional Token position ID
        uint256 makerAmount; // Amount maker gives (collateral if BUY, outcome tokens if SELL)
        uint256 takerAmount; // Amount maker receives (outcome tokens if BUY, collateral if SELL)
        Side side;
        uint256 feeRateBps;
        uint256 nonce;
        uint256 expiration;
        bytes signature;
    }

    bytes32 public constant DOMAIN_TYPEHASH =
        keccak256(
            "EIP712Domain(string name,string version,uint256 chainId,address verifyingContract)"
        );
    bytes32 public constant ORDER_TYPEHASH =
        keccak256(
            "Order(address maker,address taker,uint256 tokenId,uint256 makerAmount,uint256 takerAmount,uint8 side,uint256 feeRateBps,uint256 nonce,uint256 expiration)"
        );

    IERC20 public immutable collateralToken;
    IConditionalTokens public immutable ctf;
    address public operator;

    bytes32 public immutable DOMAIN_SEPARATOR;

    mapping(bytes32 => uint256) public filledAmounts;
    mapping(address => mapping(uint256 => bool)) public cancelledNonces;

    event OrderFilled(
        bytes32 indexed orderHash,
        address indexed maker,
        address indexed taker,
        uint256 tokenId,
        Side side,
        uint256 filledAmount
    );
    event OrderCancelled(address indexed maker, uint256 nonce);
    event OperatorUpdated(
        address indexed previousOperator,
        address indexed newOperator
    );

    modifier onlyOperator() {
        require(
            msg.sender == operator,
            "CTFExchange: caller is not the operator"
        );
        _;
    }

    constructor(
        IERC20 _collateralToken,
        IConditionalTokens _ctf,
        address _operator
    ) {
        collateralToken = _collateralToken;
        ctf = _ctf;
        operator = _operator;

        DOMAIN_SEPARATOR = keccak256(
            abi.encode(
                DOMAIN_TYPEHASH,
                keccak256(bytes("PredictionMarketExchange")),
                keccak256(bytes("1")),
                block.chainid,
                address(this)
            )
        );
    }

    function setOperator(address newOperator) external onlyOperator {
        require(
            newOperator != address(0),
            "CTFExchange: zero address operator"
        );
        emit OperatorUpdated(operator, newOperator);
        operator = newOperator;
    }

    /// @notice Computes the EIP-712 struct hash of an order.
    function hashOrder(Order calldata order) public pure returns (bytes32) {
        return
            keccak256(
                abi.encode(
                    ORDER_TYPEHASH,
                    order.maker,
                    order.taker,
                    order.tokenId,
                    order.makerAmount,
                    order.takerAmount,
                    uint8(order.side),
                    order.feeRateBps,
                    order.nonce,
                    order.expiration
                )
            );
    }

    /// @notice Computes the typed data digest ready for ecrecover.
    function hashTypedDataV4(bytes32 structHash) public view returns (bytes32) {
        return
            keccak256(
                abi.encodePacked("\x19\x01", DOMAIN_SEPARATOR, structHash)
            );
    }

    /// @notice Validates the cryptographic signature, nonce status, expiration, and parameters of an order.
    function validateOrder(
        Order calldata order
    ) public view returns (bytes32 orderHash, bool isValid) {
        // Check if nonce has been cancelled
        if (cancelledNonces[order.maker][order.nonce]) {
            return (bytes32(0), false);
        }

        // Check if order has expired
        if (order.expiration != 0 && block.timestamp >= order.expiration) {
            return (bytes32(0), false);
        }

        // Check for non-zero amounts
        if (order.makerAmount == 0 || order.takerAmount == 0) {
            return (bytes32(0), false);
        }

        bytes32 structHash = hashOrder(order);
        orderHash = hashTypedDataV4(structHash);

        // Operator orders executed by operator
        if (order.maker == operator) {
            if (msg.sender == operator) {
                return (orderHash, true);
            }
            bool validOpSig = _isValidSignature(
                operator,
                orderHash,
                order.signature
            );
            return (orderHash, validOpSig);
        }

        // Standard maker signature verification (EOA or ERC-1271)
        bool validSig = _isValidSignature(
            order.maker,
            orderHash,
            order.signature
        );
        return (orderHash, validSig);
    }

    /// @notice Cancels an order nonce for the caller.
    function cancelOrder(uint256 nonce) external {
        cancelledNonces[msg.sender][nonce] = true;
        emit OrderCancelled(msg.sender, nonce);
    }

    /// @notice Direct fill: Caller acts as the taker to fill maker's order.
    /// @param order The maker's signed order.
    /// @param fillAmount Outcome tokens to buy (if BUY) or sell (if SELL).
    function fillOrder(Order calldata order, uint256 fillAmount) external {
        if (order.taker != address(0)) {
            require(order.taker == msg.sender, "CTFExchange: taker mismatch");
        }

        (bytes32 orderHash, bool isValid) = validateOrder(order);
        require(isValid, "CTFExchange: invalid order signature or expired");

        uint256 maxFill = order.side == Side.BUY
            ? order.takerAmount
            : order.makerAmount;
        require(
            filledAmounts[orderHash] + fillAmount <= maxFill,
            "CTFExchange: order overfilled"
        );
        filledAmounts[orderHash] += fillAmount;

        _executeTransfer(order, msg.sender, fillAmount);
        emit OrderFilled(
            orderHash,
            order.maker,
            msg.sender,
            order.tokenId,
            order.side,
            fillAmount
        );
    }

    /// @notice Operator match: Matches a BUY order and a SELL order atomically.
    /// @param buyOrder Signed maker BUY order.
    /// @param sellOrder Signed maker SELL order.
    /// @param matchAmount Quantity of outcome tokens to match.
    function matchOrders(
        Order calldata buyOrder,
        Order calldata sellOrder,
        uint256 matchAmount
    ) external onlyOperator {
        require(
            buyOrder.tokenId == sellOrder.tokenId,
            "CTFExchange: token ID mismatch"
        );
        require(buyOrder.side == Side.BUY, "CTFExchange: expected BUY order");
        require(
            sellOrder.side == Side.SELL,
            "CTFExchange: expected SELL order"
        );

        (bytes32 buyHash, bool buyValid) = validateOrder(buyOrder);
        require(buyValid, "CTFExchange: invalid buy order");

        (bytes32 sellHash, bool sellValid) = validateOrder(sellOrder);
        require(sellValid, "CTFExchange: invalid sell order");

        require(
            filledAmounts[buyHash] + matchAmount <= buyOrder.takerAmount,
            "CTFExchange: buy overfilled"
        );
        require(
            filledAmounts[sellHash] + matchAmount <= sellOrder.makerAmount,
            "CTFExchange: sell overfilled"
        );

        filledAmounts[buyHash] += matchAmount;
        filledAmounts[sellHash] += matchAmount;

        // Calculate collateral payment based on maker sell price (or buy price)
        uint256 collateralCost = (sellOrder.makerAmount > 0)
            ? (sellOrder.takerAmount * matchAmount) / sellOrder.makerAmount
            : (buyOrder.makerAmount * matchAmount) / buyOrder.takerAmount;

        address buyer = (buyOrder.maker == address(0))
            ? operator
            : buyOrder.maker;
        address seller = (sellOrder.maker == address(0))
            ? operator
            : sellOrder.maker;

        // 1. Transfer collateral from Buyer -> Seller
        if (buyer != seller && collateralCost > 0) {
            require(
                collateralToken.transferFrom(
                    buyer,
                    seller,
                    collateralCost
                ),
                "CTFExchange: collateral transfer failed"
            );
        }

        // 2. Transfer Outcome Tokens from Seller -> Buyer
        if (seller != buyer && matchAmount > 0) {
            ctf.safeTransferFrom(
                seller,
                buyer,
                buyOrder.tokenId,
                matchAmount,
                ""
            );
        }

        emit OrderFilled(
            buyHash,
            buyOrder.maker,
            sellOrder.maker,
            buyOrder.tokenId,
            Side.BUY,
            matchAmount
        );
        emit OrderFilled(
            sellHash,
            sellOrder.maker,
            buyOrder.maker,
            sellOrder.tokenId,
            Side.SELL,
            matchAmount
        );
    }

    /// @notice Operator match mint: Matches a BUY YES order and a BUY NO order atomically on the same condition.
    /// Pulls collateral from both buyers, splits into YES + NO positions on CTF, and delivers YES to buyerYes and NO to buyerNo.
    function matchMintOrders(
        Order calldata buyYesOrder,
        Order calldata buyNoOrder,
        bytes32 conditionId,
        uint256 matchAmount
    ) external onlyOperator {
        require(
            buyYesOrder.side == Side.BUY,
            "CTFExchange: expected BUY YES order"
        );
        require(
            buyNoOrder.side == Side.BUY,
            "CTFExchange: expected BUY NO order"
        );

        (bytes32 yesHash, bool yesValid) = validateOrder(buyYesOrder);
        require(yesValid, "CTFExchange: invalid buy yes order");

        (bytes32 noHash, bool noValid) = validateOrder(buyNoOrder);
        require(noValid, "CTFExchange: invalid buy no order");

        require(
            filledAmounts[yesHash] + matchAmount <= buyYesOrder.takerAmount,
            "CTFExchange: buy yes overfilled"
        );
        require(
            filledAmounts[noHash] + matchAmount <= buyNoOrder.takerAmount,
            "CTFExchange: buy no overfilled"
        );

        filledAmounts[yesHash] += matchAmount;
        filledAmounts[noHash] += matchAmount;

        // Calculate collateral required from each buyer in wei (18 decimals)
        uint256 costYes = (buyYesOrder.makerAmount * matchAmount) /
            buyYesOrder.takerAmount;
        uint256 costNo = (buyNoOrder.makerAmount * matchAmount) /
            buyNoOrder.takerAmount;

        address buyerYes = (buyYesOrder.maker == address(0))
            ? operator
            : buyYesOrder.maker;
        address buyerNo = (buyNoOrder.maker == address(0))
            ? operator
            : buyNoOrder.maker;

        // 1. Pull collateral from buyerYes
        if (buyerYes != address(this) && costYes > 0) {
            require(
                collateralToken.transferFrom(buyerYes, address(this), costYes),
                "CTFExchange: buyer YES collateral transfer failed"
            );
        }

        // 2. Pull collateral from buyerNo
        if (buyerNo != address(this) && costNo > 0) {
            require(
                collateralToken.transferFrom(buyerNo, address(this), costNo),
                "CTFExchange: buyer NO collateral transfer failed"
            );
        }

        // 3. Approve CTF and split position
        uint256 totalCollateral = matchAmount;
        collateralToken.approve(address(ctf), totalCollateral);

        uint256[] memory partition = new uint256[](2);
        partition[0] = 1;
        partition[1] = 2;
        ctf.splitPosition(
            collateralToken,
            bytes32(0),
            conditionId,
            partition,
            matchAmount
        );

        bytes32 collYes = ctf.getCollectionId(bytes32(0), conditionId, 1);
        bytes32 collNo = ctf.getCollectionId(bytes32(0), conditionId, 2);
        uint256 posIdYes = ctf.getPositionId(collateralToken, collYes);
        uint256 posIdNo = ctf.getPositionId(collateralToken, collNo);

        // 4. Deliver YES outcome tokens to buyerYes
        if (buyerYes != address(this) && matchAmount > 0) {
            ctf.safeTransferFrom(
                address(this),
                buyerYes,
                posIdYes,
                matchAmount,
                ""
            );
        }

        // 5. Deliver NO outcome tokens to buyerNo
        if (buyerNo != address(this) && matchAmount > 0) {
            ctf.safeTransferFrom(
                address(this),
                buyerNo,
                posIdNo,
                matchAmount,
                ""
            );
        }

        emit OrderFilled(
            yesHash,
            buyYesOrder.maker,
            buyNoOrder.maker,
            buyYesOrder.tokenId,
            Side.BUY,
            matchAmount
        );
        emit OrderFilled(
            noHash,
            buyNoOrder.maker,
            buyYesOrder.maker,
            buyNoOrder.tokenId,
            Side.BUY,
            matchAmount
        );
    }

    function onERC1155Received(
        address,
        address,
        uint256,
        uint256,
        bytes calldata
    ) external pure returns (bytes4) {
        return this.onERC1155Received.selector;
    }

    function onERC1155BatchReceived(
        address,
        address,
        uint256[] calldata,
        uint256[] calldata,
        bytes calldata
    ) external pure returns (bytes4) {
        return this.onERC1155BatchReceived.selector;
    }

    function _executeTransfer(
        Order calldata order,
        address taker,
        uint256 fillAmount
    ) internal {
        address maker = (order.maker == address(0)) ? operator : order.maker;
        if (order.side == Side.BUY) {
            // Maker buys tokens: maker gives collateral, receives tokens from taker
            uint256 collateralCost = (order.makerAmount * fillAmount) /
                order.takerAmount;
            if (maker != taker && collateralCost > 0) {
                require(
                    collateralToken.transferFrom(maker, taker, collateralCost),
                    "CTFExchange: maker collateral transfer failed"
                );
            }
            if (taker != maker && fillAmount > 0) {
                ctf.safeTransferFrom(
                    taker,
                    maker,
                    order.tokenId,
                    fillAmount,
                    ""
                );
            }
        } else {
            // Maker sells tokens: maker gives tokens, receives collateral from taker
            uint256 collateralReceived = (order.takerAmount * fillAmount) /
                order.makerAmount;
            if (maker != taker && fillAmount > 0) {
                ctf.safeTransferFrom(
                    maker,
                    taker,
                    order.tokenId,
                    fillAmount,
                    ""
                );
            }
            if (taker != maker && collateralReceived > 0) {
                require(
                    collateralToken.transferFrom(
                        taker,
                        maker,
                        collateralReceived
                    ),
                    "CTFExchange: taker collateral transfer failed"
                );
            }
        }
    }

    /// @notice Validates whether a signature is valid for a given signer and digest (supports ECDSA and ERC-1271).
    function _isValidSignature(
        address signer,
        bytes32 digest,
        bytes memory signature
    ) internal view returns (bool) {
        if (signer == address(0)) {
            return false;
        }

        // 1. Direct ECDSA recovery
        address recovered = recoverSigner(digest, signature);
        if (recovered == signer) {
            return true;
        }

        // 2. ERC-1271 contract check for smart contract wallets
        if (signer.code.length > 0) {
            try
                IERC1271(signer).isValidSignature(digest, signature)
            returns (bytes4 magicValue) {
                return magicValue == MAGICVALUE;
            } catch {
                return false;
            }
        }

        return false;
    }

    function recoverSigner(
        bytes32 digest,
        bytes memory signature
    ) internal pure returns (address) {
        if (signature.length != 65) return address(0);

        bytes32 r;
        bytes32 s;
        uint8 v;

        assembly {
            r := mload(add(signature, 32))
            s := mload(add(signature, 64))
            v := byte(0, mload(add(signature, 96)))
        }

        if (v < 27) v += 27;
        if (v != 27 && v != 28) return address(0);

        if (
            uint256(s) >
            0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D57617F02400967EB4920BAA4730C72
        ) {
            return address(0);
        }

        return ecrecover(digest, v, r, s);
    }
}
